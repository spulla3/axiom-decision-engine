"""Outcome feedback: error attribution, calibration, source learning and metrics."""

from __future__ import annotations

import math
import uuid
from typing import Any, Dict, List, Optional

from . import config
from .util import (canonical_json, clamp, now_iso, safe_float, sigmoid,
                   values_match)


class FeedbackError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Error attribution
# ---------------------------------------------------------------------------
def attribute_error(trace, actual_outcome, actual_label, ground_truth):
    decision = trace["decision"]
    uncertainty = trace["uncertainty"]
    p = uncertainty["p_good"]
    action = decision["outcome"]
    predicted = decision.get("predicted_label")

    steps = [s for s in trace.get("reasoning_path", []) if s.get("status") == "applied"]
    ranked = sorted(steps, key=lambda s: abs(s.get("contribution", 0)), reverse=True)
    decisive_claims = []
    decisive_evidence_ids = set()
    for step in ranked[:4]:
        claim = step.get("claim")
        if abs(step.get("contribution", 0)) >= 0.3:
            if claim and claim not in decisive_claims:
                decisive_claims.append(claim)
            decisive_evidence_ids.update(step.get("evidence_ids", []))

    mismatches = []
    gt = ground_truth or {}
    evidence_by_claim = {}
    for ev in trace.get("evidence", []):
        claim = ev["claim"]
        evidence_by_claim.setdefault(claim, []).append(ev)
        if claim in gt and not ev.get("is_derived"):
            spec = config.CLAIMS.get(claim, {})
            if not values_match(ev["value"], gt[claim], spec.get("tolerance", 0.0)):
                mismatches.append({
                    "claim": claim,
                    "claim_label": spec.get("label", claim),
                    "evidence_id": ev["id"],
                    "source": ev["source"],
                    "source_name": ev["source_name"],
                    "source_reliability": ev.get("source_reliability"),
                    "used_value": ev["value"],
                    "true_value": gt[claim],
                    "decisive": (claim in decisive_claims or
                                 ev["id"] in decisive_evidence_ids),
                })

    missing_claims = [m["claim"] for m in trace.get("missing_information", []) if m.get("blocking")]
    missing_now_supplied = [c for c in missing_claims if c in gt]
    unresolved = [c for c in trace.get("conflicts", []) if c["status"] == "unresolved"]
    conflict_claims = [c["claim"] for c in trace.get("conflicts", [])]
    thresholds = decision.get("thresholds") or {}
    nearest_threshold = min(
        (abs(p - t) for key, t in thresholds.items() if key in ("approve", "conditions", "escalate")),
        default=1.0,
    )
    gap = abs(p - (actual_label if actual_label is not None else 0.5))

    action_correct = None
    if action in ("APPROVE", "APPROVE_WITH_CONDITIONS") and actual_label is not None:
        action_correct = actual_label == 1
    elif action == "DECLINE" and actual_label is not None:
        action_correct = actual_label == 0

    hard_decline_correct = action == "DECLINE" and action_correct is True

    causes = []

    def add(code, label, score, detail):
        if score <= 0:
            return
        causes.append({
            "code": code, "label": label, "score": round(clamp(score, 0, 1), 3),
            "detail": detail,
        })

    decisive_mismatches = [m for m in mismatches if m["decisive"]]
    if decisive_mismatches:
        score = 0.65 + 0.10 * max(0, len(decisive_mismatches) - 1)
        names = ", ".join(sorted({m["source_name"] for m in decisive_mismatches}))
        add("SOURCE_ERROR", "Source data error", score,
            "{} decisive evidence item(s) disagreed with ground truth ({}).".format(
                len(decisive_mismatches), names))
    elif mismatches:
        add("SOURCE_ERROR", "Source data error", 0.18,
            "{} non-decisive evidence item(s) disagreed with ground truth.".format(
                len(mismatches)))

    if missing_claims and action != "REQUEST_MORE_INFO":
        add("MISSING_EVIDENCE", "Missing evidence", 0.45,
            "Decision proceeded with blocking gaps: {}.".format(", ".join(missing_claims)))
    elif missing_now_supplied and actual_label == 1:
        add("MISSING_EVIDENCE", "Undocumented applicant", 0.22,
            "A blocking claim was later confirmed, indicating friction from missing evidence.")

    if unresolved:
        add("CONFLICT_MISHANDLED", "Conflict handling", 0.42,
            "Unresolved conflict(s) on {} reached a final action.".format(
                ", ".join(c["claim_label"] for c in unresolved)))
    elif conflict_claims and action in ("APPROVE", "APPROVE_WITH_CONDITIONS", "DECLINE"):
        hits = [c for c in conflict_claims if c in decisive_claims]
        if hits:
            add("CONFLICT_MISHANDLED", "Conflict handling", 0.32,
                "A resolved conflict on a decisive claim ({}) was central to the action."
                .format(", ".join(hits)))

    if (nearest_threshold < 0.05 and action_correct is False and
            decision.get("decided_by") == "score_threshold"):
        add("THRESHOLD_BOUNDARY", "Threshold boundary", 0.30,
            "Prediction {:.3f} sits within 0.05 of a decision threshold.".format(p))

    if decision.get("decided_by") == "policy_gate" and action == "DECLINE" and actual_label == 1:
        add("POLICY_CONSTRAINT_ERROR", "Policy constraint error", 0.50,
            "A policy gate declined an applicant whose outcome was good ({}).".format(
                decision.get("gate_id")))

    if actual_label is not None and not hard_decline_correct:
        if gap > 0.30:
            add("MODEL_MISCALIBRATION", "Model miscalibration", 0.20 + 0.30 * gap,
                "Predicted p(good)={:.2f} versus realised outcome {} (gap {:.2f})."
                .format(p, actual_outcome, gap))
        if action in ("ESCALATE", "REQUEST_MORE_INFO") and actual_label == 1:
            add("OVER_ESCALATION", "Over-escalation", 0.22,
                "Case was routed to manual review despite a good outcome.")

    # A correct hard prediction remains "no error" unless a process cause
    # carries real weight (e.g. lucky threshold proximity).
    material = [c for c in causes if c["score"] >= 0.25]

    if not material:
        causes = []
        primary = "NO_ERROR"
        confidence = 0.95
        summary = "No material error signal. Outcome is consistent with the trace."
    else:
        causes.sort(key=lambda c: c["score"], reverse=True)
        primary = causes[0]["code"]
        confidence = clamp(causes[0]["score"] + 0.2, 0.3, 0.95)
        summary = causes[0]["detail"]

    out = {
        "primary": primary,
        "confidence": round(confidence, 3),
        "causes": causes,
        "decisive_claims": decisive_claims,
        "evidence_mismatches": mismatches,
        "missing_claims": missing_claims,
        "actual_outcome": actual_outcome,
        "actual_label": actual_label,
        "predicted_probability": p,
        "prediction_error": round(p - actual_label, 4) if actual_label is not None else None,
        "action_correct": action_correct,
        "summary": summary,
    }
    return out


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------
def _fit_calibration(pairs, initial):
    data = [(float(p["raw_score"]), int(p["actual_label"])) for p in pairs
            if p.get("actual_label") is not None]
    if len(data) < 4:
        return dict(initial), None
    init_slope = float(initial.get("slope", 0.55))
    init_intercept = float(initial.get("intercept", 0.15))
    slope = init_slope
    intercept = init_intercept
    lr = 0.12
    n = len(data)
    for _ in range(700):
        gs = 0.0
        gi = 0.0
        for x, y in data:
            pr = sigmoid(slope * x + intercept)
            gs += (pr - y) * x
            gi += (pr - y)
        gs = gs / n + 0.025 * (slope - init_slope)
        gi = gi / n + 0.025 * (intercept - init_intercept)
        slope -= lr * gs
        intercept -= lr * gi
        slope = clamp(slope, 0.30, 1.10)
        intercept = clamp(intercept, -0.45, 0.75)
    # Small samples should not be allowed to overwhelm the prior.
    w = n / (n + 4.0)
    slope = w * slope + (1 - w) * init_slope
    intercept = w * intercept + (1 - w) * init_intercept
    return {"slope": round(slope, 4), "intercept": round(intercept, 4)}, len(data)


def _brier_for(pairs, calibration):
    vals = []
    for p in pairs:
        if p.get("actual_label") is None:
            continue
        pr = sigmoid(calibration.get("slope", 0.55) * p["raw_score"] +
                     calibration.get("intercept", 0.15))
        vals.append((pr - p["actual_label"]) ** 2)
    return round(sum(vals) / len(vals), 4) if vals else None


def learn_from_outcome(store, trace, outcome, attribution):
    state = store.get_state()
    actual_label = outcome["actual_label"]
    ground_truth = outcome.get("ground_truth") or {}
    p = trace["uncertainty"]["p_good"]

    # ---- source reliability updates ----------------------------------------
    aggregate = {}
    evidence = trace.get("evidence", [])
    for ev in evidence:
        claim = ev["claim"]
        if claim not in ground_truth or ev.get("is_derived"):
            continue
        spec = config.CLAIMS.get(claim, {})
        correct = values_match(ev["value"], ground_truth[claim],
                               spec.get("tolerance", 0.0))
        sid = ev["source"]
        agg = aggregate.setdefault(sid, {"alpha_delta": 0.0, "beta_delta": 0.0,
                                         "reasons": []})
        if correct:
            agg["alpha_delta"] += 0.5
            agg["reasons"].append("{} confirmed".format(claim))
        else:
            agg["beta_delta"] += 2.0
            agg["reasons"].append("{} was wrong ({} vs truth {})".format(
                claim, ev["value"], ground_truth[claim]))

    if attribution.get("primary") == "SOURCE_ERROR":
        for mismatch in attribution.get("evidence_mismatches", []):
            if not mismatch.get("decisive"):
                continue
            sid = mismatch["source"]
            agg = aggregate.setdefault(sid, {"alpha_delta": 0.0, "beta_delta": 0.0,
                                             "reasons": []})
            agg["beta_delta"] += 0.75
            agg["reasons"].append("decisive claim {} implicated in error".format(
                mismatch["claim"]))

    source_updates = []
    for sid, agg in aggregate.items():
        if sid not in config.SOURCES:
            continue
        deduped = list(dict.fromkeys(agg["reasons"]))[:4]
        source_updates.append({
            "source_id": sid,
            "alpha_delta": round(agg["alpha_delta"], 4),
            "beta_delta": round(agg["beta_delta"], 4),
            "reason": "; ".join(deduped),
        })
    source_changes = store.apply_source_updates(source_updates) if source_updates else []

    # ---- rule weight updates ----------------------------------------------
    weights = dict(state["weights"])
    weight_updates = []
    calibration_before = dict(state["calibration"])
    brier_before = _brier_for(store.outcome_pairs(), calibration_before)

    if actual_label is not None:
        error = actual_label - p
        if abs(error) >= 0.05:
            applied = [s for s in trace.get("reasoning_path", [])
                       if s.get("status") == "applied" and s.get("weight_key")]
            for step in applied:
                key = step["weight_key"]
                before = float(weights.get(key, step.get("weight", 0.0)))
                delta = 0.10 * error * clamp(abs(step.get("shrink_factor", 0.8)), 0.3, 1.0)
                delta = clamp(delta, -0.12, 0.12)
                after = clamp(before + delta, -3.0, 3.0)
                if abs(after - before) >= 0.001:
                    weights[key] = round(after, 4)
                    weight_updates.append({
                        "weight_key": key,
                        "component": step.get("component"),
                        "before": round(before, 4),
                        "after": round(after, 4),
                        "reason": "outcome gradient (error {:+.2f})".format(error),
                    })

    # ---- recalibration ----------------------------------------------------
    pairs = store.outcome_pairs()
    calibration_after, samples = _fit_calibration(pairs, calibration_before)
    brier_after = _brier_for(pairs, calibration_after)
    if samples is None:
        calibration_after = calibration_before
        brier_after = brier_before

    # ---- persist a new engine version -------------------------------------
    note = "outcome feedback: {}".format(outcome["id"])
    version = store.save_state(weights, calibration_after, note)
    store.append_ledger("engine.updated", note, {
        "version": version,
        "from_version": state["version"],
        "calibration": calibration_after,
        "sources": [{"source_id": c["source_id"], "before": c["before"],
                     "after": c["after"]} for c in source_changes],
        "weight_changes": len(weight_updates),
        "attribution": attribution.get("primary"),
    })

    source_text = ", ".join("{} {:.2f}->{:.2f}".format(c["source_id"], c["before"],
                                                       c["after"])
                            for c in source_changes) or "no source changes"
    learning = {
        "state_version_from": state["version"],
        "state_version_to": version,
        "source_updates": source_changes,
        "weight_updates": weight_updates,
        "calibration_before": calibration_before,
        "calibration_after": calibration_after,
        "brier_before": brier_before,
        "brier_after": brier_after,
        "samples_used": samples or 0,
        "attribution_primary": attribution.get("primary"),
        "summary": ("Engine v{} -> v{}. Sources: {}. Calibration {} -> {}. "
                    "Weight updates: {}.").format(
                        state["version"], version, source_text,
                        calibration_before, calibration_after, len(weight_updates)),
    }
    return learning


# ---------------------------------------------------------------------------
# Outcome orchestration
# ---------------------------------------------------------------------------
def record_outcome(store, decision_id, actual_outcome, ground_truth=None,
                   notes="", observed_at=None):
    record = store.get_decision(decision_id)
    if not record:
        raise FeedbackError("decision not found: {}".format(decision_id))
    if record.get("outcome"):
        raise FeedbackError("outcome already recorded for this decision")
    if actual_outcome not in config.OUTCOME_LABELS:
        raise FeedbackError("unknown outcome: {}. Expected one of {}.".format(
            actual_outcome, sorted(config.OUTCOME_LABELS)))
    trace = record["trace"]
    actual_label = config.OUTCOME_LABELS[actual_outcome]
    ground_truth = ground_truth or {}
    if not isinstance(ground_truth, dict):
        raise FeedbackError("ground_truth must be an object of claim -> true value")

    attribution = attribute_error(trace, actual_outcome, actual_label, ground_truth)
    p = trace["uncertainty"]["p_good"]
    if actual_label is None:
        brier = None
        log_loss = None
    else:
        brier = round((p - actual_label) ** 2, 6)
        eps = 1e-6
        pr = clamp(p, eps, 1 - eps)
        log_loss = round(-(actual_label * math.log(pr) +
                           (1 - actual_label) * math.log(1 - pr)), 6)

    outcome = {
        "id": "out_" + uuid.uuid4().hex[:12],
        "decision_id": decision_id,
        "observed_at": observed_at or now_iso(),
        "actual_outcome": actual_outcome,
        "actual_label": actual_label,
        "ground_truth": ground_truth,
        "notes": notes,
        "brier": brier,
        "log_loss": log_loss,
        "attribution": attribution,
    }
    store.save_outcome(outcome)
    learning = learn_from_outcome(store, trace, outcome, attribution)
    store.update_outcome_learning(outcome["id"], learning)
    outcome["learning"] = learning
    return {"outcome": outcome, "metrics": compute_metrics(store)}


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def _calibration_bins(pairs, calibration=None):
    bins = [{"lo": i / 5.0, "hi": (i + 1) / 5.0, "n": 0, "sum_p": 0.0,
             "sum_y": 0, "avg_p": None, "actual_rate": None}
            for i in range(5)]
    for pair in pairs:
        y = pair.get("actual_label")
        if y is None:
            continue
        p = pair["p_good"]
        idx = min(4, max(0, int(p * 5)))
        if p == 1.0:
            idx = 4
        b = bins[idx]
        b["n"] += 1
        b["sum_p"] += p
        b["sum_y"] += y
    result = []
    for b in bins:
        if b["n"]:
            result.append({
                "lo": b["lo"], "hi": b["hi"], "n": b["n"],
                "avg_p": round(b["sum_p"] / b["n"], 3),
                "actual_rate": round(b["sum_y"] / b["n"], 3),
            })
        else:
            result.append({"lo": b["lo"], "hi": b["hi"], "n": 0,
                           "avg_p": None, "actual_rate": None})
    return result


def compute_metrics(store):
    pairs = store.outcome_pairs()
    sources = store.get_sources()
    state = store.get_state()

    calibrated = []
    for pair in pairs:
        y = pair.get("actual_label")
        if y is None:
            continue
        calibrated.append((pair["p_good"], int(y)))

    n = len(calibrated)
    if n:
        brier = sum((p - y) ** 2 for p, y in calibrated) / n
        eps = 1e-6
        log_loss = -sum(
            y * math.log(clamp(p, eps, 1 - eps)) +
            (1 - y) * math.log(clamp(1 - p, eps, 1 - eps))
            for p, y in calibrated
        ) / n
    else:
        brier = None
        log_loss = None

    labelled_predictions = [p for p in pairs if p.get("predicted_label") is not None
                            and p.get("actual_label") is not None]
    accuracy = (sum(1 for p in labelled_predictions
                    if int(p["predicted_label"]) == int(p["actual_label"])) /
                len(labelled_predictions)) if labelled_predictions else None

    bins = _calibration_bins(pairs)
    ece = 0.0
    total = sum(b["n"] for b in bins)
    if total:
        for b in bins:
            if b["n"]:
                ece += (b["n"] / total) * abs(b["avg_p"] - b["actual_rate"])

    actions = {}
    for pair in pairs:
        a = actions.setdefault(pair["decision"], {
            "action": pair["decision"], "n": 0, "good": 0, "bad": 0, "rate": None,
        })
        a["n"] += 1
        if pair.get("actual_label") == 1:
            a["good"] += 1
        elif pair.get("actual_label") == 0:
            a["bad"] += 1
    for a in actions.values():
        denom = a["good"] + a["bad"]
        a["rate"] = round(a["good"] / denom, 3) if denom else None

    attribution_counts = {}
    correct_actions = 0
    scored_actions = 0
    for pair in pairs:
        attribution = pair.get("attribution") or {}
        primary = attribution.get("primary", "NO_ERROR")
        attribution_counts[primary] = attribution_counts.get(primary, 0) + 1
        if attribution.get("action_correct") is True:
            correct_actions += 1
            scored_actions += 1
        elif attribution.get("action_correct") is False:
            scored_actions += 1

    return {
        "n_decisions": len(pairs),
        "n_outcomes": len(pairs),
        "n_labelled": n,
        "brier": round(brier, 4) if brier is not None else None,
        "log_loss": round(log_loss, 4) if log_loss is not None else None,
        "accuracy": round(accuracy, 4) if accuracy is not None else None,
        "ece": round(ece, 4) if n else None,
        "calibration_bins": bins,
        "action_stats": sorted(actions.values(), key=lambda a: a["action"]),
        "action_accuracy": round(correct_actions / scored_actions, 4) if scored_actions else None,
        "attribution_counts": attribution_counts,
        "avg_confidence": round(sum(p["confidence"] for p in pairs) / len(pairs), 4)
        if pairs else None,
        "sources": sources,
        "engine_state": {
            "version": state["version"],
            "calibration": state["calibration"],
            "weights_count": len(state["weights"]),
            "updated_at": state["created_at"],
        },
        "latest_attributions": [
            {
                "decision_id": p["decision_id"],
                "case_id": p["case_id"],
                "case_name": p["case_name"],
                "actual_outcome": p["actual_outcome"],
                "primary": (p.get("attribution") or {}).get("primary"),
                "summary": (p.get("attribution") or {}).get("summary"),
            }
            for p in pairs if p.get("attribution")
        ][-12:],
    }
