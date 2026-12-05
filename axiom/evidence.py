"""Evidence graph construction, provenance tracking and conflict detection."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from . import config
from .util import clamp, fmt_value, now_iso, safe_float, values_match

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}


class EvidenceError(ValueError):
    pass


def _effective_reliability(source_rel: float, extraction: float) -> float:
    # A noisy extractor degrades an otherwise trustworthy source, but never
    # below 55% of the source's own reliability.
    return source_rel * (0.55 + 0.45 * clamp(extraction, 0.0, 1.0))


def _normalise_value(claim: str, value, spec: dict):
    if value is None:
        return None
    ctype = spec.get("type")
    if ctype == "number":
        num = safe_float(value)
        if num is None:
            raise EvidenceError("claim '{}' expects a number, got {!r}".format(claim, value))
        return num
    if ctype == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "yes", "1"):
                return True
            if low in ("false", "no", "0"):
                return False
        if value in (0, 1):
            return bool(value)
        raise EvidenceError("claim '{}' expects a boolean".format(claim))
    return str(value).strip().lower()


def _normalise_evidence(items: List[dict], sources: Dict[str, dict], warnings: list):
    clean = []
    seen = set()
    for raw in items or []:
        item = dict(raw)
        claim = item.get("claim")
        if claim not in config.CLAIMS:
            raise EvidenceError("unknown claim: {!r}".format(claim))
        if claim == "dti_ratio":
            warnings.append("Supplied dti_ratio ignored; the engine derives DTI from "
                            "income and obligations to preserve provenance.")
            continue
        if not item.get("id"):
            item["id"] = "ev_{}_{}".format(claim, len(clean) + 1)
        if item["id"] in seen:
            raise EvidenceError("duplicate evidence id: {}".format(item["id"]))
        seen.add(item["id"])
        source_id = item.get("source")
        if source_id not in sources:
            raise EvidenceError("unknown source: {!r}".format(source_id))
        spec = config.CLAIMS[claim]
        extraction = clamp(safe_float(item.get("extraction_confidence"), 0.9) or 0.9, 0.0, 1.0)
        source_rel = sources[source_id]["reliability"]
        eff = _effective_reliability(source_rel, extraction)
        item.update({
            "claim": claim,
            "value": _normalise_value(claim, item.get("value"), spec),
            "source": source_id,
            "source_name": sources[source_id]["name"],
            "source_type": sources[source_id]["type"],
            "source_reliability": source_rel,
            "extraction_confidence": extraction,
            "effective_reliability": eff,
            "observed_at": item.get("observed_at") or now_iso(),
            "method": item.get("method") or "direct",
            "raw_ref": item.get("raw_ref") or "source://{}/{}".format(source_id, item["id"]),
            "parents": list(item.get("parents") or []),
            "is_derived": bool(item.get("is_derived")),
        })
        clean.append(item)
    return clean


def _spread(values: List[float]) -> float:
    if not values:
        return 0.0
    lo, hi = min(values), max(values)
    scale = max(abs(lo), abs(hi), 1e-9)
    return (hi - lo) / scale


def _severity_for(claim: str, ctype: str, spread: float) -> str:
    critical = config.CLAIMS[claim].get("critical", False)
    if ctype in ("bool", "category"):
        return "critical" if critical else "high"
    if spread >= 0.30:
        sev = "critical"
    elif spread >= 0.12:
        sev = "high"
    elif spread >= 0.04:
        sev = "medium"
    else:
        sev = "low"
    if not critical and sev == "critical":
        sev = "high"
    return sev


def _group_conflicts(claim: str, group: List[dict]) -> Optional[dict]:
    spec = config.CLAIMS[claim]
    ctype = spec.get("type")
    if len(group) < 2:
        return None
    values = [g["value"] for g in group]
    numeric = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    is_conflict = False
    spread = 0.0
    if ctype == "number" and len(numeric) == len(values):
        spread = _spread(numeric)
        tol = spec.get("tolerance", 0.0)
        scale = max(max(abs(v) for v in numeric), 1.0)
        is_conflict = spread > max(tol, 1e-9) and (spread * scale) > 1e-6
        # tolerance is relative; compare each pair against the larger value
        if not is_conflict:
            is_conflict = any(
                abs(a - b) / max(abs(a), abs(b), 1e-9) > tol
                for i, a in enumerate(numeric) for b in numeric[i + 1:]
            )
    else:
        is_conflict = any(str(v) != str(values[0]) for v in values[1:])

    if not is_conflict:
        return None

    severity = _severity_for(claim, ctype, spread)
    ranked = sorted(group, key=lambda g: (g["effective_reliability"], g["extraction_confidence"]),
                    reverse=True)
    top, second = ranked[0], ranked[1]
    gap = top["effective_reliability"] - second["effective_reliability"]
    spec_critical = spec.get("critical", False)
    unresolved = gap < 0.12 and severity in ("high", "critical")
    if severity == "critical" and spread > 0.5 and gap < 0.25:
        unresolved = True

    display_values = []
    for g in ranked:
        display_values.append({
            "evidence_id": g["id"],
            "source": g["source"],
            "source_name": g["source_name"],
            "value": g["value"],
            "display": fmt_value(g["value"], spec),
            "reliability": round(g["effective_reliability"], 4),
            "extraction_confidence": round(g["extraction_confidence"], 4),
        })

    if unresolved:
        rationale = ("Top sources are within {:.0f} reliability points and the "
                     "disagreement is {}; automation cannot safely resolve it."
                     .format(gap * 100, severity))
    else:
        rationale = ("Resolved by source reliability: {} leads {} by {:.0f} points."
                     .format(top["source_name"], second["source_name"], gap * 100))
    return {
        "id": "cf_{}".format(claim),
        "claim": claim,
        "claim_label": spec["label"],
        "severity": severity,
        "spread": round(spread, 4),
        "values": display_values,
        "chosen_evidence_id": top["id"],
        "chosen_value": top["value"],
        "chosen_display": fmt_value(top["value"], spec),
        "resolution": {
            "rule": "highest_effective_reliability",
            "chosen_source": top["source"],
            "confidence_gap": round(gap, 4),
            "unresolved": unresolved,
            "rationale": rationale,
        },
        "status": "unresolved" if unresolved else "resolved",
        "critical_claim": spec_critical,
    }


def build_graph(evidence_items: List[dict], sources: Dict[str, dict],
                case_id: str = "") -> dict:
    """Build the evidence graph, resolve claims and detect conflicts.

    Returns nodes, edges, per-claim states, conflicts and completeness signals.
    """
    warnings: list = []
    items = _normalise_evidence(evidence_items, sources, warnings)

    def compute_states(items_in):
        states = {}
        groups = {}
        for item in items_in:
            groups.setdefault(item["claim"], []).append(item)
        conflicts = []
        for claim, group in groups.items():
            spec = config.CLAIMS[claim]
            ranked = sorted(group, key=lambda g: (g["effective_reliability"],
                                                  g["extraction_confidence"]), reverse=True)
            chosen = ranked[0]
            conflict = _group_conflicts(claim, group)
            # Reliability of corroborating sources: independence-adjusted OR.
            if conflict is None and len(group) > 1:
                miss = 1.0
                for g in group:
                    miss *= (1.0 - g["effective_reliability"])
                combined = clamp(1.0 - miss, 0.0, 0.995)
            else:
                combined = chosen["effective_reliability"]
            if conflict and conflict["status"] == "unresolved":
                combined = chosen["effective_reliability"] * 0.80
            if conflict:
                conflicts.append(conflict)
            states[claim] = {
                "claim": claim,
                "label": spec["label"],
                "value": chosen["value"],
                "display": fmt_value(chosen["value"], spec),
                "chosen_evidence_id": chosen["id"],
                "source": chosen["source"],
                "source_name": chosen["source_name"],
                "evidence_ids": [g["id"] for g in ranked],
                "reliability": round(combined, 4),
                "source_reliability": round(chosen["source_reliability"], 4),
                "extraction_confidence": round(chosen["extraction_confidence"], 4),
                "spread": conflict["spread"] if conflict else 0.0,
                "conflict_id": conflict["id"] if conflict else None,
                "status": ("unresolved_conflict" if conflict and conflict["status"] == "unresolved"
                           else "resolved_conflict" if conflict else
                           "corroborated" if len(group) > 1 else "single_source"),
                "n_sources": len({g["source"] for g in group}),
                "order": list(config.CLAIMS).index(claim),
            }
        return states, conflicts

    states, conflicts = compute_states(items)

    # Derive DTI with explicit provenance rather than trusting a supplied value.
    income = states.get("annual_income")
    obligations = states.get("monthly_obligations")
    if income and obligations:
        annual = safe_float(income["value"])
        monthly = safe_float(obligations["value"])
        if annual and annual > 0 and monthly is not None:
            dti = round(monthly / (annual / 12.0), 4)
            parent_ids = [income["chosen_evidence_id"], obligations["chosen_evidence_id"]]
            derived = {
                "id": "ev_derived_dti",
                "claim": "dti_ratio",
                "value": dti,
                "source": "underwriting_calc",
                "source_name": sources["underwriting_calc"]["name"],
                "source_type": sources["underwriting_calc"]["type"],
                "source_reliability": sources["underwriting_calc"]["reliability"],
                "extraction_confidence": 0.99,
                "effective_reliability": _effective_reliability(
                    sources["underwriting_calc"]["reliability"], 0.99),
                "observed_at": now_iso(),
                "method": "deterministic formula",
                "raw_ref": "calc://dti/{}".format(case_id or "case"),
                "parents": parent_ids,
                "is_derived": True,
                "derivation": "monthly_obligations / (annual_income / 12)",
            }
            items.append(derived)
            states, conflicts = compute_states(items)

    # ---- graph nodes / edges ------------------------------------------------
    nodes = []
    for item in items:
        spec = config.CLAIMS[item["claim"]]
        nodes.append({
            "id": item["id"],
            "claim": item["claim"],
            "claim_label": spec["label"],
            "value": item["value"],
            "display": fmt_value(item["value"], spec),
            "source": item["source"],
            "source_name": item["source_name"],
            "source_type": item["source_type"],
            "source_reliability": round(item["source_reliability"], 4),
            "effective_reliability": round(item["effective_reliability"], 4),
            "extraction_confidence": round(item["extraction_confidence"], 4),
            "observed_at": item["observed_at"],
            "method": item["method"],
            "raw_ref": item["raw_ref"],
            "is_derived": item["is_derived"],
            "parents": item["parents"],
            "provenance": {
                "source_id": item["source"],
                "source_name": item["source_name"],
                "source_type": item["source_type"],
                "raw_ref": item["raw_ref"],
                "method": item["method"],
                "observed_at": item["observed_at"],
                "retrieved_at": item.get("retrieved_at") or now_iso(),
                "derivation": item.get("derivation"),
                "parents": item["parents"],
            },
            "order": list(config.CLAIMS).index(item["claim"]),
            "derived": item["is_derived"],
        })
    nodes_by_id = {n["id"]: n for n in nodes}

    edges = []
    edge_keys = set()

    def add_edge(src, dst, kind, **extra):
        key = (src, dst, kind)
        if key in edge_keys or src == dst or src not in nodes_by_id or dst not in nodes_by_id:
            return
        edge_keys.add(key)
        edge = {"id": "e{}".format(len(edges) + 1), "from": src, "to": dst, "type": kind}
        edge.update(extra)
        edges.append(edge)

    for node in nodes:
        for parent in node["parents"]:
            add_edge(parent, node["id"], "derived_from", claim=node["claim"])

    for conflict in conflicts:
        chosen = conflict["chosen_evidence_id"]
        for val in conflict["values"]:
            if val["evidence_id"] != chosen:
                add_edge(chosen, val["evidence_id"], "contradicts",
                         claim=conflict["claim"], severity=conflict["severity"])

    grouped = {}
    for node in nodes:
        grouped.setdefault(node["claim"], []).append(node)
    for claim, group in grouped.items():
        if len(group) < 2:
            continue
        # corroboration between agreeing distinct-source items
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if a["source"] == b["source"]:
                    continue
                spec = config.CLAIMS[claim]
                if values_match(a["value"], b["value"], spec.get("tolerance", 0.0)):
                    add_edge(a["id"], b["id"], "corroborates", claim=claim)

    # ---- completeness -------------------------------------------------------
    required = list(config.POLICY["required_claims"])
    optional = list(config.POLICY["optional_claims"])
    missing_required = [c for c in required if c not in states]
    missing_optional = [c for c in optional if c not in states]
    total_weight = len(required) + 0.25 * len(optional)
    present_weight = (len(required) - len(missing_required)) + 0.25 * (len(optional) - len(missing_optional))
    coverage = round(present_weight / total_weight, 4) if total_weight else 1.0

    missing_information = []
    for claim in missing_required:
        spec = config.CLAIMS[claim]
        missing_information.append({
            "claim": claim, "label": spec["label"], "blocking": True,
            "why": spec.get("why", "Required for a policy-compliant decision"),
            "impact": "Blocks a final decision until supplied.",
        })
    for claim in missing_optional:
        spec = config.CLAIMS[claim]
        missing_information.append({
            "claim": claim, "label": spec["label"], "blocking": False,
            "why": spec.get("why", "Improves confidence"),
            "impact": "Reduces confidence; decision may still proceed.",
        })

    present_states = list(states.values())
    avg_rel = (sum(s["reliability"] for s in present_states) / len(present_states)
               if present_states else 0.0)
    avg_ext = (sum(s["extraction_confidence"] for s in present_states) / len(present_states)
               if present_states else 0.0)
    penalty = 0.0
    for conflict in conflicts:
        p = config.SEVERITY_PENALTY.get(conflict["severity"], 0.05)
        if conflict["status"] == "unresolved":
            p *= 1.5
        penalty += p
    conflict_penalty = round(min(0.55, penalty), 4)

    return {
        "nodes": nodes,
        "edges": edges,
        "claims": states,
        "conflicts": conflicts,
        "missing_information": missing_information,
        "coverage": coverage,
        "avg_reliability": round(avg_rel, 4),
        "avg_extraction": round(avg_ext, 4),
        "conflict_penalty": conflict_penalty,
        "warnings": warnings,
        "stats": {
            "evidence_count": len(nodes),
            "source_count": len({n["source"] for n in nodes}),
            "conflict_count": len(conflicts),
            "unresolved_conflicts": sum(1 for c in conflicts if c["status"] == "unresolved"),
            "missing_required": len(missing_required),
            "missing_optional": len(missing_optional),
            "corroborations": sum(1 for e in edges if e["type"] == "corroborates"),
        },
    }
