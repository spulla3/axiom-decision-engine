"""SQLite persistence: decisions, outcomes, source priors, engine versions and
a tamper-evident hash-chained ledger."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config
from .util import canonical_json, now_iso, sha256_hex

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = Path(os.environ.get("AXIOM_DB", ROOT / "data" / "axiom.db"))

GENESIS_PREV = "0" * 64


def default_weights() -> dict:
    weights = {}
    for comp in config.COMPONENTS:
        if comp.get("type") == "category":
            for value, weight in comp["weights"].items():
                weights["{}:{}".format(comp["id"], value)] = weight
        else:
            for band in comp["bands"]:
                weights["{}:{}".format(comp["id"], band["label"])] = band["weight"]
    return weights


SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    case_id TEXT,
    case_name TEXT,
    created_at TEXT NOT NULL,
    state_version INTEGER NOT NULL,
    decision TEXT NOT NULL,
    p_good REAL NOT NULL,
    confidence REAL NOT NULL,
    raw_score REAL NOT NULL,
    predicted_label INTEGER,
    trace_json TEXT NOT NULL,
    trace_hash TEXT NOT NULL,
    prev_trace_hash TEXT,
    input_json TEXT
);
CREATE TABLE IF NOT EXISTS outcomes (
    id TEXT PRIMARY KEY,
    decision_id TEXT UNIQUE NOT NULL,
    observed_at TEXT NOT NULL,
    actual_outcome TEXT NOT NULL,
    actual_label INTEGER,
    ground_truth_json TEXT,
    notes TEXT,
    brier REAL,
    log_loss REAL,
    attribution_json TEXT,
    learning_json TEXT,
    FOREIGN KEY (decision_id) REFERENCES decisions(id)
);
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    alpha REAL NOT NULL,
    beta REAL NOT NULL,
    base_reliability REAL NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS engine_state (
    version INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    weights_json TEXT NOT NULL,
    calibration_json TEXT NOT NULL,
    note TEXT
);
CREATE TABLE IF NOT EXISTS ledger (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_created ON decisions(created_at);
CREATE INDEX IF NOT EXISTS idx_ledger_seq ON ledger(seq);
"""


class Store:
    def __init__(self, path=None):
        self.path = Path(path) if path else DEFAULT_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    # -- infrastructure ----------------------------------------------------
    @contextmanager
    def connect(self):
        conn = sqlite3.connect(str(self.path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init(self):
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            self._seed_sources(conn)
            count = conn.execute("SELECT COUNT(*) AS n FROM engine_state").fetchone()["n"]
            if count == 0:
                conn.execute(
                    "INSERT INTO engine_state(version, created_at, weights_json, calibration_json, note) "
                    "VALUES(1, ?, ?, ?, ?)",
                    (
                        now_iso(),
                        canonical_json(default_weights()),
                        canonical_json({"slope": 0.55, "intercept": 0.15}),
                        "baseline policy weights",
                    ),
                )
            count = conn.execute("SELECT COUNT(*) AS n FROM ledger").fetchone()["n"]
            if count == 0:
                self._append_ledger(conn, "ledger.genesis", "axiom",
                                    {"schema": "axiom-ledger/v1", "engine": config.ENGINE_VERSION})

    def _seed_sources(self, conn):
        strength = config.SOURCE_PRIOR_STRENGTH
        ts = now_iso()
        for source_id, meta in config.SOURCES.items():
            base = meta["base_reliability"]
            conn.execute(
                "INSERT OR IGNORE INTO sources(source_id, alpha, beta, base_reliability, updated_at) "
                "VALUES(?, ?, ?, ?, ?)",
                (source_id, base * strength, (1 - base) * strength, base, ts),
            )

    def reset(self):
        with self.connect() as conn:
            for table in ("outcomes", "decisions", "sources", "engine_state", "ledger"):
                conn.execute("DROP TABLE IF EXISTS {}".format(table))
            conn.executescript(SCHEMA)
            self._seed_sources(conn)
            conn.execute(
                "INSERT INTO engine_state(version, created_at, weights_json, calibration_json, note) "
                "VALUES(1, ?, ?, ?, ?)",
                (
                    now_iso(),
                    canonical_json(default_weights()),
                    canonical_json({"slope": 0.55, "intercept": 0.15}),
                    "baseline policy weights",
                ),
            )
            self._append_ledger(conn, "ledger.genesis", "axiom",
                                {"schema": "axiom-ledger/v1", "engine": config.ENGINE_VERSION})

    # -- sources -----------------------------------------------------------
    def get_sources(self):
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM sources ORDER BY source_id").fetchall()
        out = []
        for row in rows:
            reliability = row["alpha"] / (row["alpha"] + row["beta"])
            meta = config.SOURCES.get(row["source_id"], {})
            out.append({
                "source_id": row["source_id"],
                "name": meta.get("name", row["source_id"]),
                "type": meta.get("type", "unknown"),
                "description": meta.get("description", ""),
                "base_reliability": row["base_reliability"],
                "reliability": round(reliability, 4),
                "alpha": round(row["alpha"], 4),
                "beta": round(row["beta"], 4),
                "updated_at": row["updated_at"],
            })
        return out

    def get_sources_map(self):
        return {s["source_id"]: s for s in self.get_sources()}

    def apply_source_updates(self, updates):
        """updates: list of {source_id, alpha_delta, beta_delta, reason}"""
        ts = now_iso()
        before = {s["source_id"]: s["reliability"] for s in self.get_sources()}
        with self.connect() as conn:
            for upd in updates:
                conn.execute(
                    "UPDATE sources SET alpha = alpha + ?, beta = beta + ?, updated_at = ? "
                    "WHERE source_id = ?",
                    (float(upd.get("alpha_delta", 0.0)),
                     float(upd.get("beta_delta", 0.0)), ts, upd["source_id"]),
                )
        after = {s["source_id"]: s["reliability"] for s in self.get_sources()}
        changes = []
        for upd in updates:
            sid = upd["source_id"]
            if sid not in after:
                continue
            changes.append({
                "source_id": sid,
                "name": config.SOURCES.get(sid, {}).get("name", sid),
                "before": round(before.get(sid, 0), 4),
                "after": round(after.get(sid, 0), 4),
                "reason": upd.get("reason", ""),
            })
        return changes

    # -- engine state ------------------------------------------------------
    def get_state(self, version=None):
        with self.connect() as conn:
            if version is None:
                row = conn.execute(
                    "SELECT * FROM engine_state ORDER BY version DESC LIMIT 1"
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM engine_state WHERE version = ?", (version,)
                ).fetchone()
        if not row:
            raise KeyError("engine state not found")
        return {
            "version": row["version"],
            "created_at": row["created_at"],
            "weights": json.loads(row["weights_json"]),
            "calibration": json.loads(row["calibration_json"]),
            "note": row["note"],
        }

    def save_state(self, weights, calibration, note):
        with self.connect() as conn:
            row = conn.execute("SELECT MAX(version) AS v FROM engine_state").fetchone()
            version = (row["v"] or 0) + 1
            conn.execute(
                "INSERT INTO engine_state(version, created_at, weights_json, calibration_json, note) "
                "VALUES(?, ?, ?, ?, ?)",
                (version, now_iso(), canonical_json(weights),
                 canonical_json(calibration), note),
            )
        return version

    def list_states(self):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT version, created_at, note FROM engine_state ORDER BY version"
            ).fetchall()
        return [dict(r) for r in rows]

    # -- decisions ---------------------------------------------------------
    def latest_trace_hash(self):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT trace_hash FROM decisions ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        return row["trace_hash"] if row else GENESIS_PREV

    def save_decision(self, trace):
        d = trace["decision"]
        u = trace["uncertainty"]
        hashes = trace["hashes"]
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO decisions(id, case_id, case_name, created_at, state_version, "
                "decision, p_good, confidence, raw_score, predicted_label, trace_json, "
                "trace_hash, prev_trace_hash, input_json) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    trace["trace_id"], trace["case"]["id"], trace["case"]["name"],
                    trace["generated_at"], trace["engine"]["state_version"],
                    d["outcome"], u["p_good"], u["confidence"],
                    trace["score"]["raw"], d.get("predicted_label"),
                    canonical_json(trace), hashes["trace_hash"],
                    hashes["prev_trace_hash"], canonical_json(trace["case"]),
                ),
            )
            self._append_ledger(
                conn, "decision.created", trace["trace_id"],
                {
                    "trace_hash": hashes["trace_hash"],
                    "decision": d["outcome"],
                    "p_good": u["p_good"],
                    "confidence": u["confidence"],
                    "case_id": trace["case"]["id"],
                    "state_version": trace["engine"]["state_version"],
                },
            )
        return trace["trace_id"]

    def list_decisions(self, limit=50):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT d.*, o.actual_outcome, o.actual_label, o.attribution_json, "
                "o.learning_json FROM decisions d "
                "LEFT JOIN outcomes o ON o.decision_id = d.id "
                "ORDER BY d.created_at DESC, d.rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for row in rows:
            attribution = json.loads(row["attribution_json"]) if row["attribution_json"] else None
            outcome = None
            if row["actual_outcome"]:
                outcome = {
                    "actual_outcome": row["actual_outcome"],
                    "actual_label": row["actual_label"],
                    "attribution": attribution,
                    "learning": json.loads(row["learning_json"]) if row["learning_json"] else None,
                }
            out.append({
                "id": row["id"],
                "case_id": row["case_id"],
                "case_name": row["case_name"],
                "created_at": row["created_at"],
                "decision": row["decision"],
                "p_good": row["p_good"],
                "confidence": row["confidence"],
                "state_version": row["state_version"],
                "trace_hash": row["trace_hash"],
                "outcome": outcome,
            })
        return out

    def get_decision(self, decision_id):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT d.*, o.id AS outcome_id, o.observed_at, o.actual_outcome, "
                "o.actual_label, o.ground_truth_json, o.notes, o.attribution_json, "
                "o.learning_json, o.brier AS outcome_brier, o.log_loss AS outcome_log_loss "
                "FROM decisions d LEFT JOIN outcomes o ON o.decision_id = d.id "
                "WHERE d.id = ?", (decision_id,)
            ).fetchone()
        if not row:
            return None
        trace = json.loads(row["trace_json"])
        outcome = None
        if row["outcome_id"]:
            outcome = {
                "id": row["outcome_id"],
                "observed_at": row["observed_at"],
                "actual_outcome": row["actual_outcome"],
                "actual_label": row["actual_label"],
                "ground_truth": json.loads(row["ground_truth_json"] or "{}"),
                "notes": row["notes"],
                "attribution": json.loads(row["attribution_json"] or "{}"),
                "learning": json.loads(row["learning_json"] or "{}"),
                "brier": row["outcome_brier"],
                "log_loss": row["outcome_log_loss"],
            }
        return {"trace": trace, "outcome": outcome}

    # -- outcomes ----------------------------------------------------------
    def save_outcome(self, outcome):
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO outcomes(id, decision_id, observed_at, actual_outcome, "
                "actual_label, ground_truth_json, notes, brier, log_loss, attribution_json) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    outcome["id"], outcome["decision_id"], outcome["observed_at"],
                    outcome["actual_outcome"], outcome["actual_label"],
                    canonical_json(outcome.get("ground_truth", {})),
                    outcome.get("notes", ""), outcome.get("brier"),
                    outcome.get("log_loss"), canonical_json(outcome.get("attribution", {})),
                ),
            )
            self._append_ledger(
                conn, "outcome.recorded", outcome["decision_id"],
                {
                    "outcome_id": outcome["id"],
                    "actual_outcome": outcome["actual_outcome"],
                    "actual_label": outcome["actual_label"],
                    "decision_id": outcome["decision_id"],
                },
            )
        return outcome["id"]

    def update_outcome_learning(self, outcome_id, learning):
        with self.connect() as conn:
            conn.execute(
                "UPDATE outcomes SET learning_json = ? WHERE id = ?",
                (canonical_json(learning), outcome_id),
            )

    def outcome_pairs(self):
        """All decisions joined to their outcomes, for calibration/metrics."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT d.id, d.case_id, d.case_name, d.decision, d.p_good, d.confidence, "
                "d.raw_score, d.predicted_label, d.state_version, d.created_at, "
                "d.trace_json, o.actual_outcome, o.actual_label, o.attribution_json "
                "FROM decisions d JOIN outcomes o ON o.decision_id = d.id "
                "ORDER BY d.created_at"
            ).fetchall()
        pairs = []
        for row in rows:
            pairs.append({
                "decision_id": row["id"],
                "case_id": row["case_id"],
                "case_name": row["case_name"],
                "decision": row["decision"],
                "p_good": row["p_good"],
                "confidence": row["confidence"],
                "raw_score": row["raw_score"],
                "predicted_label": row["predicted_label"],
                "state_version": row["state_version"],
                "created_at": row["created_at"],
                "actual_outcome": row["actual_outcome"],
                "actual_label": row["actual_label"],
                "attribution": json.loads(row["attribution_json"]) if row["attribution_json"] else None,
                "trace": json.loads(row["trace_json"]),
            })
        return pairs

    # -- ledger ------------------------------------------------------------
    def _append_ledger(self, conn, kind, ref, payload):
        last = conn.execute(
            "SELECT hash FROM ledger ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev = last["hash"] if last else GENESIS_PREV
        ts = now_iso()
        body = {"ts": ts, "kind": kind, "ref": ref, "payload": payload}
        digest = sha256_hex(prev + canonical_json(body))
        conn.execute(
            "INSERT INTO ledger(ts, kind, ref, payload_json, prev_hash, hash) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (ts, kind, ref, canonical_json(payload), prev, digest),
        )
        return digest

    def append_ledger(self, kind, ref, payload):
        with self.connect() as conn:
            return self._append_ledger(conn, kind, ref, payload)

    def ledger_events(self, limit=100):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ledger ORDER BY seq DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "seq": r["seq"], "ts": r["ts"], "kind": r["kind"], "ref": r["ref"],
                "payload": json.loads(r["payload_json"]), "prev_hash": r["prev_hash"],
                "hash": r["hash"],
            }
            for r in rows
        ]

    def ledger_tip(self):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
            count = conn.execute("SELECT COUNT(*) AS n FROM ledger").fetchone()["n"]
        if not row:
            return {"count": 0, "hash": None, "seq": 0}
        return {"count": count, "hash": row["hash"], "seq": row["seq"], "ts": row["ts"]}

    def verify_ledger(self):
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM ledger ORDER BY seq").fetchall()
        prev = GENESIS_PREV
        problems = []
        for row in rows:
            body = {
                "ts": row["ts"], "kind": row["kind"],
                "ref": row["ref"], "payload": json.loads(row["payload_json"]),
            }
            expected = sha256_hex(prev + canonical_json(body))
            if row["prev_hash"] != prev:
                problems.append({"seq": row["seq"], "issue": "prev_hash mismatch"})
            if row["hash"] != expected:
                problems.append({"seq": row["seq"], "issue": "hash mismatch"})
            prev = row["hash"]
        return {
            "valid": not problems,
            "events": len(rows),
            "problems": problems,
            "tip": prev if rows else None,
            "checked_at": now_iso(),
        }
