"""HTTP API + static audit console (stdlib only, no build step)."""

from __future__ import annotations

import json
import mimetypes
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import config
from .demo import run_demo
from .engine import DecisionEngine
from .evidence import EvidenceError
from .feedback import FeedbackError, compute_metrics, record_outcome
from .scenarios import SCENARIOS, get_scenario
from .store import Store

STATIC_DIR = Path(__file__).resolve().parent / "static"


def build_overview(store):
    decisions = store.list_decisions(limit=60)
    metrics = compute_metrics(store)
    latest_by_case = {}
    for decision in decisions:
        latest_by_case.setdefault(decision["case_id"], decision)

    scenarios = []
    for scenario in SCENARIOS:
        latest = latest_by_case.get(scenario["id"])
        outcome = scenario.get("outcome")
        scenarios.append({
            "id": scenario["id"],
            "name": scenario["name"],
            "subtitle": scenario["subtitle"],
            "tags": scenario.get("tags", []),
            "applicant": scenario["case"].get("applicant"),
            "description": scenario["case"].get("description"),
            "outcome_template": outcome,
            "last_decision_id": latest["id"] if latest else None,
            "last_decision": latest["decision"] if latest else None,
            "last_outcome": latest["outcome"]["actual_outcome"] if latest and latest["outcome"] else None,
        })

    state = store.get_state()
    return {
        "scenarios": scenarios,
        "decisions": decisions,
        "metrics": metrics,
        "sources": store.get_sources(),
        "engine": {
            "version": config.ENGINE_VERSION,
            "state_version": state["version"],
            "calibration": state["calibration"],
            "policy_id": config.POLICY["id"],
            "policy_version": config.POLICY["version"],
            "policy_name": config.POLICY["name"],
            "thresholds": config.POLICY["thresholds"],
            "states": store.list_states(),
        },
        "ledger": store.ledger_tip(),
    }


class AxiomHandler(BaseHTTPRequestHandler):
    server_version = "AXIOM/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Keep the console focused on actionable errors.
        if args and str(args[0]).startswith("4"):
            print("[http] " + (fmt % args))

    # -- plumbing ---------------------------------------------------------
    def _send_json(self, payload, status=200):
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message, hint=None):
        payload = {"error": message}
        if hint:
            payload["hint"] = hint
        self._send_json(payload, status)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("invalid JSON body: {}".format(exc))

    def _send_file(self, path: Path):
        try:
            resolved = path.resolve()
            resolved.relative_to(STATIC_DIR.resolve())
            body = resolved.read_bytes()
        except ValueError:
            self._error(403, "forbidden")
            return
        except (FileNotFoundError, IsADirectoryError):
            self._error(404, "not found")
            return
        ctype = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        if resolved.suffix == ".js":
            ctype = "application/javascript"
        if resolved.suffix == ".css":
            ctype = "text/css"
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or
                                                   ctype in ("application/javascript", "application/json") else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # -- routing ----------------------------------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path in ("/", "/index.html"):
                self._send_file(STATIC_DIR / "index.html")
                return
            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                self._send_file(STATIC_DIR / rel)
                return
            if path == "/api/health":
                self._send_json({"ok": True, "engine": config.ENGINE_VERSION})
                return
            if path == "/api/overview":
                self._send_json(build_overview(self.server.store))
                return
            if path == "/api/scenarios":
                self._send_json({"scenarios": build_overview(self.server.store)["scenarios"]})
                return
            if path == "/api/decisions":
                self._send_json({"decisions": self.server.store.list_decisions(100)})
                return
            if path.startswith("/api/decisions/"):
                decision_id = path[len("/api/decisions/"):]
                record = self.server.store.get_decision(decision_id)
                if not record:
                    self._error(404, "decision not found")
                    return
                scenario = get_scenario(record["trace"]["case"].get("scenario_id"))
                record["outcome_template"] = scenario.get("outcome") if scenario else None
                self._send_json(record)
                return
            if path == "/api/metrics":
                self._send_json(compute_metrics(self.server.store))
                return
            if path == "/api/sources":
                self._send_json({"sources": self.server.store.get_sources()})
                return
            if path == "/api/ledger":
                self._send_json({
                    "events": self.server.store.ledger_events(200),
                    "verification": self.server.store.verify_ledger(),
                })
                return
            if path == "/api/ledger/verify":
                self._send_json(self.server.store.verify_ledger())
                return
            self._error(404, "unknown endpoint")
        except Exception as exc:  # pragma: no cover - safety net
            traceback.print_exc()
            self._error(500, "internal error", str(exc))

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self._body()
        except ValueError as exc:
            self._error(400, str(exc))
            return
        try:
            if path == "/api/decisions":
                self._handle_decide(body)
                return
            if path.startswith("/api/decisions/") and path.endswith("/outcome"):
                decision_id = path[len("/api/decisions/"):-len("/outcome")]
                self._handle_outcome(decision_id, body)
                return
            if path == "/api/demo/run":
                report = run_demo(self.server.store, self.server.engine, reset=True)
                self._send_json({"report": report, "overview": build_overview(self.server.store)})
                return
            if path == "/api/reset":
                self.server.store.reset()
                self._send_json({"ok": True, "overview": build_overview(self.server.store)})
                return
            self._error(404, "unknown endpoint")
        except (EvidenceError, FeedbackError, ValueError) as exc:
            self._error(400, str(exc))
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error(500, "internal error", str(exc))

    def _handle_decide(self, body):
        scenario = None
        if body.get("scenario_id"):
            scenario = get_scenario(body["scenario_id"])
            if not scenario:
                self._error(404, "scenario not found")
                return
            case = scenario["case"]
            evidence = scenario["evidence"]
            scenario_id = scenario["id"]
        elif body.get("evidence") and body.get("case"):
            case = body["case"]
            evidence = body["evidence"]
            if not case.get("id"):
                import uuid
                case["id"] = "case_" + uuid.uuid4().hex[:8]
            scenario_id = None
        else:
            self._error(400, "provide scenario_id or case + evidence")
            return

        trace = self.server.engine.decide(
            case, evidence, prev_trace_hash=self.server.store.latest_trace_hash(),
            scenario_id=scenario_id,
        )
        self.server.store.save_decision(trace)
        record = self.server.store.get_decision(trace["trace_id"])
        if scenario:
            record["outcome_template"] = scenario.get("outcome")
        self._send_json(record, 201)

    def _handle_outcome(self, decision_id, body):
        result = record_outcome(
            self.server.store, decision_id,
            body.get("actual_outcome", ""),
            body.get("ground_truth") or {},
            body.get("notes") or "",
        )
        record = self.server.store.get_decision(decision_id)
        self._send_json({
            "outcome": result["outcome"],
            "metrics": result["metrics"],
            "decision": record,
            "overview": build_overview(self.server.store),
        })


def serve(host="127.0.0.1", port=8000, db_path=None):
    store = Store(db_path)
    engine = DecisionEngine(store)
    httpd = ThreadingHTTPServer((host, port), AxiomHandler)
    httpd.daemon_threads = True
    httpd.store = store
    httpd.engine = engine
    print("AXIOM audit console: http://{}:{}/".format(host, port))
    print("database: {}".format(store.path))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        httpd.server_close()
