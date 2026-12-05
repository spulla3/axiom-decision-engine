"""Unit and API tests for AXIOM. Stdlib unittest only.

Run with:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from axiom import config
from axiom.demo import run_demo
from axiom.engine import DecisionEngine
from axiom.feedback import attribute_error, compute_metrics, record_outcome
from axiom.scenarios import SCENARIOS, get_scenario
from axiom.server import AxiomHandler
from axiom.util import canonical_json, sha256_hex
from axiom.store import Store


def fresh_store():
    directory = tempfile.mkdtemp(prefix="axiom-test-")
    return Store(Path(directory) / "axiom.db")


def decide(store, engine, scenario_id):
    scenario = get_scenario(scenario_id)
    trace = engine.decide(
        scenario["case"], scenario["evidence"],
        prev_trace_hash=store.latest_trace_hash(), scenario_id=scenario_id,
    )
    store.save_decision(trace)
    return trace


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.engine = DecisionEngine(self.store)

    def test_trace_hash_is_recomputable_and_tamper_evident(self):
        trace = decide(self.store, self.engine, "case_001")
        body = copy.deepcopy(trace)
        body["hashes"] = {}
        recomputed = sha256_hex(canonical_json(body))
        self.assertEqual(recomputed, trace["hashes"]["trace_hash"])

        tampered = copy.deepcopy(body)
        tampered["uncertainty"]["p_good"] = 0.01
        self.assertNotEqual(sha256_hex(canonical_json(tampered)),
                            trace["hashes"]["trace_hash"])

    def test_trace_contains_every_audit_section(self):
        trace = decide(self.store, self.engine, "case_001")
        required = {
            "schema_version", "trace_id", "generated_at", "case", "engine",
            "inputs_hash", "evidence", "evidence_graph", "claims", "conflicts",
            "missing_information", "reasoning_path", "score", "uncertainty",
            "policy_constraints", "decision", "counterfactuals", "outcome", "hashes",
        }
        self.assertTrue(required.issubset(trace.keys()))
        self.assertTrue(trace["trace_id"].startswith("trc_"))
        self.assertEqual(len(trace["hashes"]["inputs_hash"]), 64)
        self.assertEqual(len(trace["hashes"]["trace_hash"]), 64)
        self.assertTrue(trace["policy_constraints"])
        self.assertTrue(trace["reasoning_path"])

    def test_inputs_hash_is_stable_for_same_inputs_and_state(self):
        scenario = get_scenario("case_001")
        state = self.store.get_state()
        sources = self.store.get_sources_map()
        first = self.engine.decide(scenario["case"], scenario["evidence"],
                                   state=state, sources=sources,
                                   prev_trace_hash=self.store.latest_trace_hash(),
                                   scenario_id="case_001")
        second = self.engine.decide(scenario["case"], scenario["evidence"],
                                    state=state, sources=sources,
                                    prev_trace_hash=self.store.latest_trace_hash(),
                                    scenario_id="case_001")
        self.assertEqual(first["hashes"]["inputs_hash"], second["hashes"]["inputs_hash"])
        self.assertNotEqual(first["trace_id"], second["trace_id"])

    def test_decision_is_deterministic_for_same_state(self):
        scenario = get_scenario("case_001")
        state = self.store.get_state()
        sources = self.store.get_sources_map()
        first = self.engine.decide(scenario["case"], scenario["evidence"],
                                   state=state, sources=sources,
                                   prev_trace_hash=self.store.latest_trace_hash(),
                                   scenario_id="case_001")
        second = self.engine.decide(scenario["case"], scenario["evidence"],
                                    state=state, sources=sources,
                                    prev_trace_hash=self.store.latest_trace_hash(),
                                    scenario_id="case_001")
        self.assertEqual(first["decision"]["outcome"], second["decision"]["outcome"])
        self.assertEqual(first["uncertainty"]["p_good"], second["uncertainty"]["p_good"])
        self.assertEqual(first["score"]["raw"], second["score"]["raw"])


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.engine = DecisionEngine(self.store)

    def test_conflicting_bureaus_are_detected_and_resolved(self):
        trace = decide(self.store, self.engine, "case_007")
        self.assertTrue(trace["conflicts"])
        conflict = trace["conflicts"][0]
        self.assertEqual(conflict["claim"], "credit_score")
        self.assertEqual(conflict["severity"], "high")
        self.assertEqual(conflict["status"], "resolved")
        self.assertGreater(conflict["spread"], 0.10)
        values = {v["source"] for v in conflict["values"]}
        self.assertIn("bureau_alpha", values)
        self.assertIn("bureau_beta", values)
        self.assertFalse(conflict["resolution"]["unresolved"])

    def test_degraded_source_turns_conflict_unresolved_and_escalates(self):
        self.store.apply_source_updates([
            {"source_id": "bureau_alpha", "alpha_delta": 0, "beta_delta": 6,
             "reason": "test: degrade alpha"},
        ])
        trace = decide(self.store, self.engine, "case_007")
        conflict = trace["conflicts"][0]
        self.assertEqual(conflict["status"], "unresolved")
        self.assertTrue(conflict["resolution"]["unresolved"])
        self.assertEqual(trace["decision"]["outcome"], "ESCALATE")
        self.assertEqual(trace["decision"]["gate_id"], "P-CONF")

    def test_derived_dti_has_parent_provenance(self):
        trace = decide(self.store, self.engine, "case_001")
        dti = [e for e in trace["evidence"] if e["claim"] == "dti_ratio"]
        self.assertTrue(dti, "derived DTI evidence should exist")
        node = dti[0]
        self.assertTrue(node["is_derived"])
        self.assertTrue(node["parents"])
        graph_ids = {e["id"] for e in trace["evidence"]}
        self.assertTrue(set(node["parents"]).issubset(graph_ids))

    def test_graph_edges_reference_existing_nodes(self):
        trace = decide(self.store, self.engine, "case_007")
        ids = {n["id"] for n in trace["evidence_graph"]["nodes"]}
        for edge in trace["evidence_graph"]["edges"]:
            self.assertIn(edge["from"], ids)
            self.assertIn(edge["to"], ids)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.engine = DecisionEngine(self.store)

    def test_missing_documents_force_request_more_info(self):
        trace = decide(self.store, self.engine, "case_003")
        self.assertEqual(trace["decision"]["outcome"], "REQUEST_MORE_INFO")
        self.assertEqual(trace["decision"]["decided_by"], "policy_gate")
        self.assertGreater(trace["uncertainty"]["missing_required"], 0)
        failed = [g for g in trace["policy_constraints"] if g["status"] == "fail"]
        self.assertTrue(any(g["effect"] == "REQUEST_MORE_INFO" for g in failed))

    def test_sanctions_hit_forces_decline(self):
        trace = decide(self.store, self.engine, "case_004")
        self.assertEqual(trace["decision"]["outcome"], "DECLINE")
        self.assertEqual(trace["decision"]["gate_id"], "P-SANC")
        self.assertFalse(trace["decision"]["recommended_limit"])

    def test_clean_case_has_no_failed_gates(self):
        trace = decide(self.store, self.engine, "case_001")
        failed = [g for g in trace["policy_constraints"] if g["status"] == "fail"]
        self.assertEqual(failed, [])
        self.assertEqual(trace["decision"]["decided_by"], "score_threshold")


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.engine = DecisionEngine(self.store)

    def test_outcome_updates_sources_calibration_and_engine_version(self):
        scenario = get_scenario("case_002")
        trace = decide(self.store, self.engine, "case_002")
        alpha_before = {s["source_id"]: s["reliability"] for s in self.store.get_sources()}
        state_before = self.store.get_state()

        outcome = scenario["outcome"]
        result = record_outcome(
            self.store, trace["trace_id"], outcome["actual_outcome"],
            outcome.get("ground_truth", {}), outcome.get("notes", ""),
        )
        record = self.store.get_decision(trace["trace_id"])
        self.assertIsNotNone(record["outcome"])
        learning = result["outcome"]["learning"]
        self.assertGreater(learning["state_version_to"], state_before["version"])
        self.assertTrue(learning["weight_updates"])

        alpha_after = {s["source_id"]: s["reliability"] for s in self.store.get_sources()}
        self.assertLess(alpha_after["bureau_alpha"], alpha_before["bureau_alpha"])
        self.assertIn(result["outcome"]["attribution"]["primary"],
                      ("SOURCE_ERROR", "MODEL_MISCALIBRATION"))

    def test_outcome_cannot_be_recorded_twice(self):
        trace = decide(self.store, self.engine, "case_001")
        record_outcome(self.store, trace["trace_id"], "GOOD", {})
        with self.assertRaises(Exception):
            record_outcome(self.store, trace["trace_id"], "GOOD", {})

    def test_unknown_outcome_is_rejected(self):
        trace = decide(self.store, self.engine, "case_001")
        with self.assertRaises(Exception):
            record_outcome(self.store, trace["trace_id"], "NOT_A_REAL_OUTCOME", {})

    def test_error_attribution_flags_source_mismatch(self):
        scenario = get_scenario("case_002")
        trace = decide(self.store, self.engine, "case_002")
        outcome = scenario["outcome"]
        attribution = attribute_error(
            trace, outcome["actual_outcome"],
            config.OUTCOME_LABELS[outcome["actual_outcome"]],
            outcome["ground_truth"],
        )
        self.assertEqual(attribution["primary"], "SOURCE_ERROR")
        mismatched = {m["source"] for m in attribution["evidence_mismatches"]}
        self.assertIn("bureau_alpha", mismatched)
        self.assertTrue(any(m["decisive"] for m in attribution["evidence_mismatches"]))

    def test_correct_gate_decline_is_not_blamed_on_miscalibration(self):
        trace = decide(self.store, self.engine, "case_004")
        attribution = attribute_error(trace, "FRAUD", 0, {})
        self.assertNotEqual(attribution["primary"], "MODEL_MISCALIBRATION")

    def test_metrics_shape(self):
        trace = decide(self.store, self.engine, "case_001")
        record_outcome(self.store, trace["trace_id"], "GOOD", {})
        metrics = compute_metrics(self.store)
        for key in ("n_outcomes", "brier", "log_loss", "accuracy", "ece",
                    "calibration_bins", "attribution_counts", "action_accuracy"):
            self.assertIn(key, metrics)
        self.assertEqual(metrics["n_outcomes"], 1)
        self.assertGreaterEqual(metrics["brier"], 0.0)
        self.assertLessEqual(metrics["brier"], 1.0)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.engine = DecisionEngine(self.store)

    def test_ledger_chains_decisions_outcomes_and_updates(self):
        trace = decide(self.store, self.engine, "case_001")
        record_outcome(self.store, trace["trace_id"], "GOOD", {})
        result = self.store.verify_ledger()
        self.assertTrue(result["valid"])
        self.assertGreaterEqual(result["events"], 4)
        kinds = [e["kind"] for e in self.store.ledger_events(50)]
        self.assertIn("decision.created", kinds)
        self.assertIn("outcome.recorded", kinds)
        self.assertIn("engine.updated", kinds)

    def test_tampering_with_payload_breaks_verification(self):
        decide(self.store, self.engine, "case_001")
        with sqlite3.connect(str(self.store.path)) as conn:
            conn.execute(
                "UPDATE ledger SET payload_json = ? WHERE kind = 'decision.created'",
                (json.dumps({"tampered": True}),),
            )
        result = self.store.verify_ledger()
        self.assertFalse(result["valid"])
        self.assertTrue(result["problems"])

    def test_reset_restores_baseline_and_clears_ledger(self):
        decide(self.store, self.engine, "case_001")
        self.store.reset()
        self.assertEqual(self.store.list_decisions(), [])
        self.assertEqual(self.store.get_state()["version"], 1)
        for source in self.store.get_sources():
            self.assertAlmostEqual(source["reliability"], source["base_reliability"], places=3)
        verification = self.store.verify_ledger()
        self.assertTrue(verification["valid"])
        self.assertEqual(verification["events"], 1)  # genesis only


class DemoTests(unittest.TestCase):
    def test_demo_teaches_engine_and_changes_fresh_case(self):
        store = fresh_store()
        engine = DecisionEngine(store)
        report = run_demo(store, engine, reset=True)

        self.assertEqual(len(report["steps"]), 6)
        self.assertTrue(all(step["attribution"] for step in report["steps"]))
        self.assertTrue(report["ledger"]["valid"])
        self.assertGreater(report["metrics"]["n_outcomes"], 0)
        fresh = report["fresh_case"]
        self.assertIsNotNone(fresh)
        self.assertLess(fresh["post_learning"]["p_good"],
                        fresh["pre_learning"]["p_good"])
        self.assertTrue(fresh["decision_changed"])
        self.assertEqual(fresh["pre_learning"]["conflicts"][0]["status"], "resolved")
        self.assertEqual(fresh["post_learning"]["conflicts"][0]["status"], "unresolved")


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = fresh_store()
        cls.engine = DecisionEngine(cls.store)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), AxiomHandler)
        cls.httpd.daemon_threads = True
        cls.httpd.store = cls.store
        cls.httpd.engine = cls.engine
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def request(self, path, method="GET", payload=None):
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = Request("http://127.0.0.1:{}{}".format(self.port, path), data=body,
                      method=method, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as res:
            return res.status, json.loads(res.read().decode("utf-8"))

    def test_health_and_overview(self):
        status, data = self.request("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

        status, data = self.request("/api/overview")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["scenarios"]), len(SCENARIOS))
        self.assertIn("engine", data)
        self.assertIn("metrics", data)

    def test_static_console_is_served(self):
        req = Request("http://127.0.0.1:{}/".format(self.port))
        with urlopen(req, timeout=10) as res:
            html = res.read().decode("utf-8")
        self.assertEqual(res.status, 200)
        self.assertIn("AXIOM", html)

    def test_decide_inspect_and_record_outcome(self):
        status, record = self.request("/api/decisions", "POST",
                                      {"scenario_id": "case_001"})
        self.assertEqual(status, 201)
        trace_id = record["trace"]["trace_id"]
        self.assertIsNone(record["outcome"])

        status, record = self.request("/api/decisions/" + trace_id)
        self.assertEqual(status, 200)
        self.assertEqual(record["trace"]["trace_id"], trace_id)

        status, result = self.request(
            "/api/decisions/{}/outcome".format(trace_id), "POST",
            {"actual_outcome": "GOOD", "ground_truth": {}, "notes": "api test"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["outcome"]["actual_outcome"], "GOOD")
        self.assertIn("metrics", result)
        self.assertEqual(result["decision"]["outcome"]["actual_outcome"], "GOOD")

        status, ledger = self.request("/api/ledger/verify")
        self.assertEqual(status, 200)
        self.assertTrue(ledger["valid"])

    def test_unknown_scenario_and_decision_return_404(self):
        with self.assertRaises(HTTPError) as ctx:
            self.request("/api/decisions", "POST", {"scenario_id": "nope"})
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(HTTPError) as ctx:
            self.request("/api/decisions/trc_missing")
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
