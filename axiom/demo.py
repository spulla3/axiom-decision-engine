"""End-to-end demo: decide historical cases, learn from outcomes, then replay a
fresh conflict case with pre-learning and post-learning state."""

from __future__ import annotations

from . import config
from .feedback import compute_metrics, record_outcome
from .scenarios import FRESH, HISTORICAL, get_scenario


def _initial_sources():
    return {
        sid: {
            "source_id": sid,
            "name": meta["name"],
            "type": meta["type"],
            "description": meta["description"],
            "base_reliability": meta["base_reliability"],
            "reliability": meta["base_reliability"],
            "alpha": meta["base_reliability"] * config.SOURCE_PRIOR_STRENGTH,
            "beta": (1 - meta["base_reliability"]) * config.SOURCE_PRIOR_STRENGTH,
        }
        for sid, meta in config.SOURCES.items()
    }


def run_scenario(store, engine, scenario, state=None, sources=None, persist=True):
    case = scenario.get("case", {"id": scenario["id"], "name": scenario["name"]})
    trace = engine.decide(
        case, scenario["evidence"], state=state, sources=sources,
        prev_trace_hash=store.latest_trace_hash(),
        scenario_id=scenario["id"],
    )
    if persist:
        store.save_decision(trace)
    return trace


def run_demo(store, engine, reset=True):
    if reset:
        store.reset()

    steps = []
    for scenario in HISTORICAL:
        trace = run_scenario(store, engine, scenario)
        outcome_spec = scenario["outcome"]
        result = record_outcome(
            store, trace["trace_id"], outcome_spec["actual_outcome"],
            outcome_spec.get("ground_truth", {}), outcome_spec.get("notes", ""),
        )
        attribution = result["outcome"]["attribution"]
        learning = result["outcome"]["learning"]
        steps.append({
            "case_id": scenario["id"],
            "case_name": scenario["name"],
            "trace_id": trace["trace_id"],
            "decision": trace["decision"]["outcome"],
            "p_good": trace["uncertainty"]["p_good"],
            "confidence": trace["uncertainty"]["confidence"],
            "actual_outcome": outcome_spec["actual_outcome"],
            "attribution": attribution["primary"],
            "attribution_summary": attribution["summary"],
            "state_version_after": learning["state_version_to"],
            "source_updates": learning["source_updates"],
            "calibration_after": learning["calibration_after"],
            "brier_before": learning["brier_before"],
            "brier_after": learning["brier_after"],
            "calibration_samples": learning["samples_used"],
            "weight_updates": len(learning["weight_updates"]),
        })

    metrics = compute_metrics(store)
    initial_sources = _initial_sources()
    current_sources = store.get_sources_map()

    pre = post = None
    fresh = FRESH[0] if FRESH else None
    if fresh:
        pre = engine.decide(
            fresh["case"], fresh["evidence"], state=store.get_state(1),
            sources=initial_sources, prev_trace_hash=store.latest_trace_hash(),
            scenario_id=fresh["id"],
        )
        post = run_scenario(store, engine, fresh, persist=True)

    source_deltas = []
    for sid, initial in initial_sources.items():
        now = current_sources.get(sid)
        if not now:
            continue
        if abs(now["reliability"] - initial["reliability"]) >= 0.001:
            source_deltas.append({
                "source_id": sid,
                "name": initial["name"],
                "before": round(initial["reliability"], 4),
                "after": round(now["reliability"], 4),
                "delta": round(now["reliability"] - initial["reliability"], 4),
            })
    source_deltas.sort(key=lambda s: abs(s["delta"]), reverse=True)

    report = {
        "demo": "outcome-feedback",
        "steps": steps,
        "metrics": metrics,
        "source_deltas": source_deltas,
        "recalibration": {
            "brier_before": steps[-1]["brier_before"] if steps else None,
            "brier_after": steps[-1]["brier_after"] if steps else None,
            "samples": steps[-1]["calibration_samples"] if steps else 0,
        },
        "calibration": {
            "before": {"slope": 0.55, "intercept": 0.15},
            "after": store.get_state()["calibration"],
        },
        "engine_versions": store.list_states(),
        "ledger": store.verify_ledger(),
        "fresh_case": None,
    }
    if pre and post:
        report["fresh_case"] = {
            "case_id": fresh["id"],
            "case_name": fresh["name"],
            "pre_learning": {
                "decision": pre["decision"]["outcome"],
                "p_good": pre["uncertainty"]["p_good"],
                "confidence": pre["uncertainty"]["confidence"],
                "conflicts": [{"claim": c["claim"], "status": c["status"],
                               "gap": c["resolution"]["confidence_gap"]}
                              for c in pre["conflicts"]],
                "trace_id": pre["trace_id"],
            },
            "post_learning": {
                "decision": post["decision"]["outcome"],
                "p_good": post["uncertainty"]["p_good"],
                "confidence": post["uncertainty"]["confidence"],
                "conflicts": [{"claim": c["claim"], "status": c["status"],
                               "gap": c["resolution"]["confidence_gap"]}
                              for c in post["conflicts"]],
                "trace_id": post["trace_id"],
            },
            "decision_changed": pre["decision"]["outcome"] != post["decision"]["outcome"],
        }
    return report
