"""Deterministic decision engine with a fully machine-readable audit trace."""

from __future__ import annotations

import copy
import uuid
from typing import Any, Dict, List, Optional

from . import config
from .evidence import build_graph
from .util import (canonical_json, clamp, fmt_money, fmt_value, now_iso,
                   sha256_hex, sigmoid)

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}


class DecisionEngine:
    def __init__(self, store):
        self.store = store

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    def decide(self, case, evidence, state=None, sources=None,
               prev_trace_hash=None, scenario_id=None):
        state = state or self.store.get_state()
        sources = sources or self.store.get_sources_map()
        prev_trace_hash = prev_trace_hash or self.store.latest_trace_hash()
        case = self._normalise_case(case, scenario_id)

        graph = build_graph(evidence, sources, case_id=case["id"])
        values = {claim: st["value"] for claim, st in graph["claims"].items()}

        raw, steps = self._score(values, graph, state["weights"])
        calibration = state["calibration"]
        p_good = sigmoid(calibration.get("slope", 0.55) * raw +
                         calibration.get("intercept", 0.15))
        p_good = clamp(p_good, 0.001, 0.999)
        quality = self._quality(graph)

        thresholds = config.POLICY["thresholds"]
        score_action = self._action_for_p(p_good, thresholds)
        prelim_confidence = self._confidence(score_action, p_good, quality,
                                            graph["coverage"])

        gates = self._gates(graph, values, p_good, quality, thresholds,
                            prelim_confidence)
        deny_gates = [g for g in gates if g["status"] == "fail" and g["effect"] == "DECLINE"]
        request_gates = [g for g in gates if g["status"] == "fail" and
                         g["effect"] == "REQUEST_MORE_INFO"]
        escalate_gates = [g for g in gates if g["status"] == "fail" and
                          g["effect"] == "ESCALATE"]

        if deny_gates:
            action = "DECLINE"
            decided_by = "policy_gate"
            gate_id = deny_gates[0]["id"]
        elif request_gates:
            action = "REQUEST_MORE_INFO"
            decided_by = "policy_gate"
            gate_id = request_gates[0]["id"]
        elif escalate_gates:
            action = "ESCALATE"
            decided_by = "policy_gate"
            gate_id = escalate_gates[0]["id"]
        else:
            action = score_action
            decided_by = "score_threshold"
            gate_id = None

        confidence = self._confidence(action, p_good, quality, graph["coverage"])
        if action == "DECLINE" and deny_gates:
            # Gate-driven decline is as trustworthy as the gate's evidence.
            gate_conf = deny_gates[0].get("gate_reliability", 0.9)
            confidence = max(confidence, clamp(gate_conf, 0.5, 0.99))
        confidence = clamp(confidence, 0.01, 0.99)

        limits = self._limits(values, p_good, action)
        rationale = self._rationale(action, p_good, steps, gates, gate_id)
        counterfactuals = self._counterfactuals(values, graph, state, score_action)

        n_eff = 6.0 + 30.0 * quality
        se = (p_good * (1 - p_good) / n_eff) ** 0.5
        interval = [round(clamp(p_good - 1.645 * se, 0.0, 1.0), 4),
                    round(clamp(p_good + 1.645 * se, 0.0, 1.0), 4)]

        trace = {
            "schema_version": config.SCHEMA_VERSION,
            "trace_id": "trc_" + uuid.uuid4().hex[:16],
            "generated_at": now_iso(),
            "case": case,
            "engine": {
                "name": "AXIOM",
                "version": config.ENGINE_VERSION,
                "state_version": state["version"],
                "policy_id": config.POLICY["id"],
                "policy_version": config.POLICY["version"],
                "policy_name": config.POLICY["name"],
                "calibration": calibration,
            },
            "inputs_hash": None,
            "evidence": graph["nodes"],
            "evidence_graph": {
                "nodes": graph["nodes"],
                "edges": graph["edges"],
                "claims": graph["claims"],
                "stats": graph["stats"],
                "warnings": graph["warnings"],
            },
            "claims": graph["claims"],
            "conflicts": graph["conflicts"],
            "missing_information": graph["missing_information"],
            "reasoning_path": steps,
            "score": {
                "raw": round(raw, 4),
                "calibration_slope": calibration.get("slope"),
                "calibration_intercept": calibration.get("intercept"),
                "raw_to_probability": "sigmoid(slope * raw + intercept)",
                "support_total": round(sum(s["contribution"] for s in steps
                                           if s["contribution"] > 0), 4),
                "oppose_total": round(sum(s["contribution"] for s in steps
                                          if s["contribution"] < 0), 4),
            },
            "uncertainty": {
                "p_good": round(p_good, 4),
                "p_good_interval_90": interval,
                "confidence": round(confidence, 4),
                "uncertainty": round(1 - confidence, 4),
                "evidence_quality": round(quality, 4),
                "coverage": graph["coverage"],
                "avg_reliability": graph["avg_reliability"],
                "avg_extraction": graph["avg_extraction"],
                "conflict_penalty": graph["conflict_penalty"],
                "effective_sample_size": round(n_eff, 2),
                "missing_required": graph["stats"]["missing_required"],
                "missing_optional": graph["stats"]["missing_optional"],
                "calibration_version": state["version"],
                "interpretation": self._uncertainty_text(action, p_good, confidence,
                                                         quality, graph),
            },
            "policy_constraints": gates,
            "decision": {
                "outcome": action,
                "score_action": score_action,
                "predicted_label": (1 if action in ("APPROVE", "APPROVE_WITH_CONDITIONS")
                                    else 0 if action == "DECLINE" else None),
                "decided_by": decided_by,
                "gate_id": gate_id,
                "requires_human": action in ("ESCALATE", "REQUEST_MORE_INFO"),
                "rationale": rationale,
                "requested_limit": limits["requested"],
                "current_limit": limits["current"],
                "recommended_limit": limits["recommended"],
                "limit_rationale": limits["rationale"],
                "expected_loss_usd": limits["expected_loss"],
                "thresholds": thresholds,
            },
            "counterfactuals": counterfactuals["flips"],
            "counterfactual_notes": counterfactuals["notes"],
            "outcome": None,
            "hashes": {},
        }

        inputs_hash = sha256_hex(canonical_json({
            "case": case,
            "evidence": evidence,
            "state_version": state["version"],
            "policy_version": config.POLICY["version"],
        }))
        trace["inputs_hash"] = inputs_hash
        trace["hashes"] = {"inputs_hash": inputs_hash, "prev_trace_hash": prev_trace_hash}
        body = copy.deepcopy(trace)
        body["hashes"] = {}
        trace["hashes"]["trace_hash"] = sha256_hex(canonical_json(body))
        return trace

    # ------------------------------------------------------------------
    # Normalisation & scoring
    # ------------------------------------------------------------------
    def _normalise_case(self, case, scenario_id):
        case = dict(case or {})
        cid = str(case.get("id") or "case_" + uuid.uuid4().hex[:8])
        return {
            "id": cid,
            "name": case.get("name") or cid,
            "applicant": case.get("applicant") or "Unknown applicant",
            "region": case.get("region") or "US",
            "product": case.get("product") or "credit_limit_increase",
            "description": case.get("description") or "",
            "scenario_id": scenario_id or case.get("scenario_id"),
            "notes": case.get("notes") or "",
        }

    def _match_band(self, value, bands):
        for band in bands:
            if band["lo"] <= value < band["hi"]:
                return band
        return None

    def _score(self, values, graph, weight_map):
        steps = []
        raw = 0.0
        for index, comp in enumerate(config.COMPONENTS, start=1):
            ctype = comp.get("type", "band")
            claim = comp["claim"]
            if ctype == "ratio":
                req = values.get("requested_limit")
                cur = values.get("current_limit")
                if req is None or cur is None or cur <= 0:
                    steps.append(self._skipped_step(index, comp,
                                                    "requires requested_limit and current_limit"))
                    continue
                value = (float(req) - float(cur)) / float(cur)
                chose = graph["claims"].get("requested_limit")
                cur_state = graph["claims"].get("current_limit")
                rel = min(chose["reliability"], cur_state["reliability"])
                evidence_ids = list(dict.fromkeys(
                    chose["evidence_ids"] + cur_state["evidence_ids"]))
                display = "{:+.0%}".format(value)
            else:
                if claim not in values:
                    steps.append(self._skipped_step(index, comp, "claim not available"))
                    continue
                value = values[claim]
                st = graph["claims"][claim]
                rel = st["reliability"]
                evidence_ids = st["evidence_ids"]
                spec = config.CLAIMS[claim]
                display = fmt_value(value, spec)

            if ctype == "category":
                weight_key = "{}:{}".format(comp["id"], value)
                default_weight = comp["weights"].get(value, 0.0)
                weight = float(weight_map.get(weight_key, default_weight))
                band_label = str(value)
            else:
                if ctype == "ratio":
                    band = self._match_band(value, comp["bands"])
                    if not band:
                        steps.append(self._skipped_step(index, comp, "no matching band"))
                        continue
                    band_label = band["label"]
                    weight_key = "{}:{}".format(comp["id"], band_label)
                    weight = float(weight_map.get(weight_key, band["weight"]))
                else:
                    band = self._match_band(float(value), comp["bands"])
                    if not band:
                        steps.append(self._skipped_step(index, comp, "no matching band"))
                        continue
                    band_label = band["label"]
                    weight_key = "{}:{}".format(comp["id"], band_label)
                    weight = float(weight_map.get(weight_key, band["weight"]))

            shrink = 0.55 + 0.45 * rel
            contribution = weight * shrink
            raw += contribution
            support = "support" if contribution >= 0 else "oppose"
            steps.append({
                "step": index,
                "component": comp["id"],
                "rule": comp["label"],
                "claim": claim,
                "value": value if isinstance(value, (int, float, bool)) else str(value),
                "display": display,
                "band": band_label,
                "weight_key": weight_key,
                "weight": round(weight, 4),
                "reliability": round(rel, 4),
                "shrink_factor": round(shrink, 4),
                "contribution": round(contribution, 4),
                "direction": support,
                "status": "applied",
                "evidence_ids": evidence_ids,
                "description": "{} {} -> band {} -> {:+.2f}".format(
                    comp["label"], display, band_label, contribution),
            })
        return raw, steps

    def _skipped_step(self, index, comp, reason):
        return {
            "step": index, "component": comp["id"], "rule": comp["label"],
            "claim": comp.get("claim"), "value": None, "display": "n/a",
            "band": None, "weight_key": None, "weight": 0.0, "reliability": 0.0,
            "shrink_factor": 0.0, "contribution": 0.0, "direction": "neutral",
            "status": "skipped", "reason": reason, "evidence_ids": [],
            "description": "{} skipped: {}".format(comp["label"], reason),
        }

    def _action_for_p(self, p, thresholds):
        if p >= thresholds["approve"]:
            return "APPROVE"
        if p >= thresholds["conditions"]:
            return "APPROVE_WITH_CONDITIONS"
        if p >= thresholds["escalate"]:
            return "ESCALATE"
        return "DECLINE"

    def _quality(self, graph):
        q = (graph["coverage"] *
             (0.45 + 0.55 * graph["avg_reliability"]) *
             (1.0 - graph["conflict_penalty"]) *
             (0.75 + 0.25 * graph["avg_extraction"]))
        return clamp(q, 0.0, 1.0)

    def _confidence(self, action, p, quality, coverage):
        spread = 0.55 + 0.45 * quality
        if action in ("APPROVE", "APPROVE_WITH_CONDITIONS"):
            value = 0.5 + (p - 0.5) * spread
        elif action == "DECLINE":
            value = 0.5 + ((1 - p) - 0.5) * spread
        elif action == "ESCALATE":
            value = 0.52 + 0.40 * quality
        else:  # REQUEST_MORE_INFO
            value = 0.55 + 0.35 * (1 - coverage) + 0.10 * quality
        return clamp(value, 0.01, 0.99)

    # ------------------------------------------------------------------
    # Policy gates
    # ------------------------------------------------------------------
    def _gates(self, graph, values, p, quality, thresholds, confidence):
        claims = graph["claims"]
        gates = []

        def add(gid, title, rule, status, detail, effect, severity, evidence_ids=None,
                gate_reliability=None):
            gates.append({
                "id": gid, "policy": rule, "title": title, "status": status,
                "detail": detail, "effect": effect, "severity": severity,
                "evidence_ids": evidence_ids or [],
                "gate_reliability": round(gate_reliability, 4) if gate_reliability else None,
            })

        spec = config.POLICY["rules"]
        rule_map = {r["id"]: r for r in spec}

        # Sanctions
        r = rule_map["P-SANC"]
        st = claims.get("sanctions_hit")
        if not st:
            add("P-SANC", r["title"], r["text"], "pass",
                "Screening result unavailable; treated separately as missing evidence.",
                r["effect"], r["severity"])
        elif st["value"] is True:
            add("P-SANC", r["title"], r["text"], "fail",
                "Confirmed match reported by {} (reliability {:.0%}).".format(
                    st["source_name"], st["reliability"]),
                r["effect"], r["severity"], st["evidence_ids"], st["reliability"])
        else:
            add("P-SANC", r["title"], r["text"], "pass",
                "No match on consolidated screening list.", r["effect"], r["severity"],
                st["evidence_ids"], st["reliability"])

        # Bankruptcy
        r = rule_map["P-BANK"]
        st = claims.get("bankruptcy_active")
        if not st:
            add("P-BANK", r["title"], r["text"], "pass",
                "Registry result unavailable; treated as missing evidence.",
                r["effect"], r["severity"])
        elif st["value"] is True:
            add("P-BANK", r["title"], r["text"], "fail",
                "Active bankruptcy on registry record.", r["effect"], r["severity"],
                st["evidence_ids"], st["reliability"])
        else:
            add("P-BANK", r["title"], r["text"], "pass",
                "No active bankruptcy.", r["effect"], r["severity"],
                st["evidence_ids"], st["reliability"])

        # Identity
        r = rule_map["P-KYC"]
        st = claims.get("identity_verified")
        if not st:
            add("P-KYC", r["title"], r["text"], "fail",
                "Identity verification is missing.", r["effect"], r["severity"])
        elif st["value"] is False:
            add("P-KYC", r["title"], r["text"], "fail",
                "KYC provider could not verify the applicant.", r["effect"], r["severity"],
                st["evidence_ids"], st["reliability"])
        else:
            add("P-KYC", r["title"], r["text"], "pass",
                "Identity verified by {:.0%}-reliable source.".format(st["reliability"]),
                r["effect"], r["severity"], st["evidence_ids"], st["reliability"])

        # Completeness
        r = rule_map["P-DOC"]
        missing = [m for m in graph["missing_information"] if m["blocking"]]
        if missing:
            add("P-DOC", r["title"], r["text"], "fail",
                "Missing required evidence: {}.".format(
                    ", ".join(m["label"] for m in missing)),
                r["effect"], r["severity"])
        else:
            add("P-DOC", r["title"], r["text"], "pass",
                "All critical evidence is present.", r["effect"], r["severity"])

        # Conflicts
        r = rule_map["P-CONF"]
        unresolved = [c for c in graph["conflicts"] if c["status"] == "unresolved"]
        if unresolved:
            add("P-CONF", r["title"], r["text"], "fail",
                "Unresolved {} conflict(s) on: {}.".format(
                    "/".join(sorted({c["severity"] for c in unresolved})),
                    ", ".join(c["claim_label"] for c in unresolved)),
                r["effect"], r["severity"],
                [v["evidence_id"] for c in unresolved for v in c["values"]])
        else:
            add("P-CONF", r["title"], r["text"], "pass",
                "No unresolved material conflicts." if graph["conflicts"]
                else "No conflicting evidence detected.",
                r["effect"], r["severity"])

        # Exposure growth
        r = rule_map["P-EXPO"]
        req, cur = values.get("requested_limit"), values.get("current_limit")
        if req is not None and cur:
            ratio = (float(req) - float(cur)) / float(cur)
            if ratio > config.POLICY["max_increase_ratio"]:
                add("P-EXPO", r["title"], r["text"], "fail",
                    "Requested increase {:+.0%} exceeds {:+.0%} cap.".format(
                        ratio, config.POLICY["max_increase_ratio"]),
                    r["effect"], r["severity"])
            else:
                add("P-EXPO", r["title"], r["text"], "pass",
                    "Requested increase {:+.0%} is within cap.".format(ratio),
                    r["effect"], r["severity"])
        else:
            add("P-EXPO", r["title"], r["text"], "pass",
                "Exposure baseline unavailable; handled by completeness gate.",
                r["effect"], r["severity"])

        # Confidence gate
        r = rule_map["P-CONFIDENCE"]
        if confidence < thresholds["min_confidence"]:
            add("P-CONFIDENCE", r["title"], r["text"], "fail",
                "Decision confidence {:.0%} is below {:.0%} minimum.".format(
                    confidence, thresholds["min_confidence"]),
                r["effect"], r["severity"])
        else:
            add("P-CONFIDENCE", r["title"], r["text"], "pass",
                "Decision confidence {:.0%} meets minimum.".format(confidence),
                r["effect"], r["severity"])
        return gates

    # ------------------------------------------------------------------
    # Limits, narrative, counterfactuals
    # ------------------------------------------------------------------
    def _limits(self, values, p, action):
        req = values.get("requested_limit")
        cur = values.get("current_limit")
        income = values.get("annual_income")
        obligations = values.get("monthly_obligations")
        if req is None:
            req = cur if cur is not None else None
        out = {
            "requested": round(float(req), 2) if req is not None else None,
            "current": round(float(cur), 2) if cur is not None else None,
            "recommended": None,
            "rationale": "No limit is extended for this outcome.",
            "expected_loss": None,
        }
        if action in ("DECLINE", "ESCALATE", "REQUEST_MORE_INFO"):
            return out
        if cur is None or req is None:
            out["recommended"] = None
            out["rationale"] = "Limit cannot be sized without exposure baseline."
            return out
        disposable = None
        if income is not None and obligations is not None:
            disposable = max(0.0, float(income) / 12.0 - float(obligations))
        if action == "APPROVE":
            cap = min(float(req), float(cur) * 2.0)
            if disposable is not None:
                cap = min(cap, max(float(cur), disposable * 8.0))
            recommended = self._round_limit(cap)
            out["rationale"] = ("Full approval capped by affordability (8x monthly "
                                "disposable) and 2x exposure ceiling.")
        else:
            cap = min(float(req), float(cur) * 1.5)
            if disposable is not None:
                cap = min(cap, max(float(cur), disposable * 4.0))
            recommended = self._round_limit(cap)
            out["rationale"] = ("Conditional approval: increment capped at 50% and "
                                "4x monthly disposable income pending review.")
        out["recommended"] = recommended
        loss_rate = 0.45
        out["expected_loss"] = round((1 - p) * recommended * loss_rate, 2)
        return out

    def _round_limit(self, value):
        return int(max(0, round(value / 100.0) * 100))

    def _rationale(self, action, p, steps, gates, gate_id):
        if gate_id:
            gate = next((g for g in gates if g["id"] == gate_id), None)
            if gate:
                return "{} by policy {}: {}".format(action, gate_id, gate["detail"])
        applied = [s for s in steps if s["status"] == "applied"]
        supports = sorted([s for s in applied if s["contribution"] > 0],
                          key=lambda s: s["contribution"], reverse=True)[:3]
        opposes = sorted([s for s in applied if s["contribution"] < 0],
                         key=lambda s: s["contribution"])[:3]
        sup = "; ".join("{} {} ({:+.2f})".format(s["rule"], s["display"],
                                                 s["contribution"]) for s in supports)
        opp = "; ".join("{} {} ({:+.2f})".format(s["rule"], s["display"],
                                                 s["contribution"]) for s in opposes)
        head = "{} at calibrated p(good)={:.2f}. ".format(action, p)
        if sup:
            head += "Strongest support: {}. ".format(sup)
        if opp:
            head += "Strongest drag: {}.".format(opp)
        else:
            head += "No material opposing factors."
        return head.strip()

    def _recompute_raw(self, values, graph, weight_map):
        # DTI must be re-derived from modified income / obligations.
        income = values.get("annual_income")
        obligations = values.get("monthly_obligations")
        if income and obligations is not None and float(income) > 0:
            values = dict(values)
            values["dti_ratio"] = float(obligations) / (float(income) / 12.0)
        raw, _ = self._score(values, graph, weight_map)
        return raw

    def _counterfactuals(self, values, graph, state, base_action):
        weight_map = state["weights"]
        calibration = state["calibration"]
        thresholds = config.POLICY["thresholds"]

        def label_for(vals):
            raw = self._recompute_raw(vals, graph, weight_map)
            p = clamp(sigmoid(calibration.get("slope", 0.55) * raw +
                              calibration.get("intercept", 0.15)), 0.001, 0.999)
            return self._action_for_p(p, thresholds)

        base = dict(values)
        flips = []
        notes = []
        candidates = []

        if "credit_score" in base:
            current = float(base["credit_score"])
            candidates.append(("credit_score", "Credit score",
                               [v for v in range(560, 841, 5)], "score"))
        if "annual_income" in base and float(base["annual_income"]) > 0:
            current = float(base["annual_income"])
            candidates.append(("annual_income", "Annual income",
                               [round(current * f, -2) for f in
                                [0.60 + 0.02 * i for i in range(41)]], "money"))
        if "delinquencies_24m" in base:
            current = float(base["delinquencies_24m"])
            candidates.append(("delinquencies_24m", "Delinquencies",
                               list(range(0, 6)), "count"))
        if "utilization_pct" in base:
            current = float(base["utilization_pct"])
            candidates.append(("utilization_pct", "Utilization",
                               list(range(5, 101, 5)), "percent"))
        if "requested_limit" in base and "current_limit" in base:
            current = float(base["requested_limit"])
            cur = float(base["current_limit"])
            candidates.append(("requested_limit", "Requested limit",
                               [round(cur * (0.5 + 0.05 * i), -2) for i in range(31)],
                               "money"))

        for claim, label, domain, fmt in candidates:
            current = float(base[claim])
            best = None
            for candidate in domain:
                if abs(candidate - current) < 1e-9:
                    continue
                trial = dict(base)
                trial[claim] = candidate
                if label_for(trial) != base_action:
                    if best is None or abs(candidate - current) < abs(best - current):
                        best = candidate
            if best is not None:
                spec = config.CLAIMS[claim]
                flips.append({
                    "claim": claim,
                    "claim_label": label,
                    "current": current,
                    "current_display": fmt_value(current, spec),
                    "flip_value": best,
                    "flip_display": fmt_value(best, spec),
                    "result": label_for({**base, claim: best}),
                    "direction": "increase" if best > current else "decrease",
                    "delta_pct": round(abs(best - current) / max(abs(current), 1e-9), 4),
                    "note": "Score path only; hard policy gates are not re-run.",
                })
            else:
                notes.append("No score-path flip found for {} within the tested range."
                             .format(label))

        flips.sort(key=lambda f: f["delta_pct"])
        notes.append("Counterfactuals replay the scoring/calibration path only; "
                     "policy gates are evaluated separately.")
        return {"flips": flips[:5], "notes": notes}

    def _uncertainty_text(self, action, p, confidence, quality, graph):
        bits = []
        bits.append("Calibrated probability of a good outcome is {:.0%}".format(p))
        bits.append("decision confidence is {:.0%}".format(confidence))
        bits.append("evidence quality is {:.0%}".format(quality))
        if graph["conflicts"]:
            bits.append("{} conflict(s), {} unresolved".format(
                len(graph["conflicts"]), graph["stats"]["unresolved_conflicts"]))
        if graph["stats"]["missing_required"]:
            bits.append("{} required claim(s) missing".format(
                graph["stats"]["missing_required"]))
        bits.append("action is {}".format(action))
        return "; ".join(bits) + "."
