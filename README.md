# AXIOM — a self-auditing decision engine

AXIOM makes a lending decision **and** produces the evidence it would need to defend that decision. Every run emits a machine-readable trace that binds each rule to source-level provenance, surfaces conflicting evidence, quantifies uncertainty, records the policy gates that overrode the score, and links the whole thing into a tamper-evident audit ledger.

When the real outcome arrives, the engine attributes the error, updates source reliability and rule weights, refits its calibration, and writes a new versioned engine state. The demo proves the loop works: six historical outcomes teach the engine, then the same fresh case flips from `APPROVE` to `ESCALATE`.

```
evidence → evidence graph → reasoning path → uncertainty → conflicts
        → policy gates → decision → trace hash → outcome → attribution → learning
```

- Python 3.9+, standard library only
- SQLite persistence, no external services
- Vanilla HTML/CSS/JS audit console, no build step
- 25 unit + API tests

---

## Quick start

```bash
# 1. Run the full outcome-feedback demo (resets data/axiom.db by design)
python3 run.py demo

# 2. Open the audit console
python3 run.py serve
#    http://127.0.0.1:8000

# 3. Run the tests
python3 -m unittest discover -s tests -v
```

Other CLI commands:

```bash
python3 run.py scenarios                 # decision queue + last verdicts
python3 run.py decide case_007           # one scenario, printed audit summary
python3 run.py metrics                   # Brier, ECE, attribution counts
python3 run.py verify                    # verify the hash-chained ledger
python3 run.py reset --yes               # clear decisions/outcomes/learning
python3 run.py demo --ephemeral          # demo in a throwaway DB
python3 run.py demo --json report.json   # choose the report path
```

Configuration:

- `--db PATH` or `AXIOM_DB` chooses the SQLite file. Default: `data/axiom.db`.
- `--no-color` disables ANSI output. Global flags work before or after the subcommand.
- The console binds to `127.0.0.1:8000` by default. Use `python3 run.py serve --port 8765`.

> The demo and the console's **Run learning demo** button call `Store.reset()`. They delete decisions, outcomes, learned source priors, engine versions, and the ledger, then rebuild them from the seed scenarios.

---

## What the demo shows

`python3 run.py demo` runs six historical cases, records their known outcomes, and then replays the fresh conflict case twice: once against engine state v1, once against the learned state.

| # | Case | Decision before outcome | p(good) | Actual outcome | Attribution |
|---|------|------------------------|---------|----------------|-------------|
| 1 | Anika Rao — clean file | `APPROVE` | 0.962 | `GOOD` | `NO_ERROR` |
| 2 | Marcus Bell — bureau split | `APPROVE` | 0.937 | `DEFAULT` | `SOURCE_ERROR` |
| 3 | Priya Shah — incomplete file | `REQUEST_MORE_INFO` | 0.782 | `GOOD` | `NO_ERROR` |
| 4 | Orion Logistics — sanctions | `DECLINE` | 0.958 | `FRAUD` | `NO_ERROR` |
| 5 | Diego Santos — thin file | `DECLINE` | 0.051 | `DEFAULT` | `NO_ERROR` |
| 6 | Leila Haddad — income split | `APPROVE_WITH_CONDITIONS` | 0.712 | `DEFAULT` | `MODEL_MISCALIBRATION` |

Fresh case, **Nadia Okafor** — same bureau pattern that burned the model in case 2:

| | Decision | p(good) | Confidence | Credit-score conflict |
|---|---|---|---|---|
| Before learning (v1) | `APPROVE` | 0.953 | 0.917 | resolved, gap 0.175 |
| After learning (v7) | `ESCALATE` | 0.675 | 0.815 | unresolved, gap 0.040 |

Why it flips: case 2's ground truth shows Bureau Alpha's credit score was wrong. Its Beta posterior is penalised, its reliability drops from 0.93 to about 0.81, and the fresh case's 114-point bureau disagreement can no longer be resolved by reliability. The `P-CONF` policy gate routes it to human review.

Learning summary from the current demo:

- Source reliability: Bureau Alpha `0.930 → 0.812`, Payslip OCR `0.840 → 0.734`, Bureau Beta `0.780 → 0.801`.
- Calibration: `{slope: 0.55, intercept: 0.15}` → `{slope: 0.3222, intercept: -0.3967}`.
- Retrospective Brier on the six labelled outcomes: `0.3354 → 0.3120` after recalibration.
- Historical prediction metrics (the predictions were made before the final fit): Brier `0.3921`, log loss `1.2504`, action accuracy `0.6000`, ECE `0.4003`, n=6.
- Ledger: 20 events, hash chain valid, engine versions v1–v7.

The console's demo report shows the same data, including per-case attributions and source moves.

---

## Architecture

```
run.py                  CLI: serve, demo, decide, metrics, verify, reset
axiom/
  config.py             sources, claim schema, policy pack, bands, outcome taxonomy
  util.py               canonical JSON, SHA-256, sigmoid/clamp, formatting
  store.py              SQLite, source priors, versioned engine state, hash-chained ledger
  evidence.py           normalisation, provenance, derivation, corroboration, conflicts
  engine.py             scoring, calibration, uncertainty, policy gates, limits, trace
  feedback.py           error attribution, source/rule learning, recalibration, metrics
  scenarios.py          six historical cases, one fresh conflict case
  demo.py               decide → record outcome → learn → replay fresh case
  server.py             JSON API + static file server (stdlib HTTP)
  static/
    index.html          audit console shell
    styles.css          dark console, responsive layout
    app.js              trace rendering, evidence graph SVG, metrics rail, demo modal
tests/
  test_axiom.py         25 tests: trace, evidence, policy, learning, ledger, API, demo
```

### 1. Evidence

Evidence items are normalised into a claim schema (`config.CLAIMS`). Each item keeps its raw reference, retrieval method, observation time, source, extraction confidence, and derived-from parents.

Effective reliability combines source trust and extraction quality:

```
effective = source_reliability × (0.55 + 0.45 × extraction_confidence)
```

When several sources report the same claim:

- Agreement above tolerance produces **corroboration**. Combined reliability increases as independent sources agree.
- Disagreement produces a **conflict** with a relative spread, severity (`low` → `critical`), ranked source values, and a resolution.
- Conflicts resolve to the highest effective-reliability source unless the top two sources are close (gap < 0.12 on a high/critical conflict). Close conflicts stay **unresolved** and trigger escalation.
- DTI is never accepted from a feed. It is deterministically derived from income and obligations, with the two parent evidence IDs recorded.

The trace contains both a flat `evidence` list and an `evidence_graph` with typed edges: `derived_from`, `corroborates`, `contradicts`.

### 2. Reasoning path

Each scoring component is a banded rule (credit score, DTI, delinquencies, utilisation, tenure, account age, employment status, exposure increase). A decision records one step per component:

```json
{
  "rule": "Credit score",
  "claim": "credit_score",
  "display": "768",
  "band": "740+",
  "weight": 2.08,
  "step_score": 2.08,
  "contribution": 2.08,
  "shrink_factor": 0.99,
  "evidence_ids": ["ev_credit_alpha", "ev_beta_merge"],
  "reliability": 0.9133,
  "status": "applied"
}
```

Steps that cannot be scored are still emitted with `status: "skipped"` and a reason, so the absence of a factor is auditable too. Contributions are shrunk by evidence quality; the raw score is the sum.

The probability is calibrated:

```
p(good) = sigmoid(slope × raw_score + intercept)
```

### 3. Uncertainty

The trace reports:

- `p_good` and a 90% interval derived from an effective sample size (a function of evidence quality)
- decision confidence, adjusted for action distance from the threshold
- evidence quality, coverage, average reliability, average extraction confidence, conflict penalty
- missing required and optional claims
- calibration state version
- a plain-language interpretation

Coverage means "fraction of required claims present"; quality blends coverage, reliability, extraction, and conflict severity.

### 4. Policy and decision

The policy pack (`responsible-lending` v3) runs hard gates:

| Gate | Effect | Trigger |
|---|---|---|
| `P-SANC` | `DECLINE` | Confirmed sanctions match |
| `P-BANK` | `DECLINE` | Active bankruptcy |
| `P-KYC` | `REQUEST_MORE_INFO` | Identity not verified |
| `P-DOC` | `REQUEST_MORE_INFO` | Any required claim missing |
| `P-CONF` | `ESCALATE` | Unresolved high/critical conflict |
| `P-EXPO` | `ESCALATE` | Requested increase > 1.5× current limit |
| `P-CONFIDENCE` | `ESCALATE` | Confidence below 0.60 |

Deny gates beat request gates, which beat escalate gates. Otherwise the calibrated score thresholds decide:

| p(good) | Action |
|---|---|
| ≥ 0.78 | `APPROVE` |
| 0.64–0.78 | `APPROVE_WITH_CONDITIONS` |
| 0.50–0.64 | `ESCALATE` |
| < 0.50 | `DECLINE` |

The decision block includes the selected action, whether it came from a gate or the score, the gate ID, `requires_human`, current/requested/recommended limits, expected loss, rationale, and thresholds in force.

Counterfactuals report the minimal single-claim movement that would flip the **score-path** verdict, e.g. "if credit score moved down from 768 to 656, decision becomes DECLINE". They deliberately do not re-run policy gates.

### 5. Trace and ledger

Each trace has:

- `inputs_hash` — SHA-256 of the normalised case, evidence, state version, and policy version
- `trace_hash` — SHA-256 of the canonical trace body with `hashes` removed
- `prev_trace_hash` — the previous decision's trace hash, forming a chain

Saving a decision, recording an outcome, and updating engine state each append an event to a separate hash-chained ledger:

```
event_hash = SHA256(previous_event_hash + canonical_json({ts, kind, ref, payload}))
```

`python3 run.py verify` (or `GET /api/ledger/verify`) recomputes the whole chain and reports the first broken link. Editing a payload, hash, or `prev_hash` invalidates it. The ledger is tamper-evident, not tamper-proof: an attacker with write access can rebuild the chain from the edited content. Production would anchor the tip in an external append-only store.

### 6. Outcome feedback and attribution

Recording an outcome stores the observed label, notes, ground truth, Brier/log loss, full attribution, and the learning event.

Attribution compares the trace to ground truth and ranks causes:

| Code | Meaning |
|---|---|
| `SOURCE_ERROR` | Evidence disagreed with ground truth, weighted by whether it was decisive |
| `MISSING_EVIDENCE` | Decision proceeded with blocking gaps, or missing data caused friction |
| `CONFLICT_MISHANDLED` | Unresolved or decisive resolved conflict reached a final action |
| `THRESHOLD_BOUNDARY` | Wrong action within 0.05 of a score threshold |
| `POLICY_CONSTRAINT_ERROR` | A hard gate declined a good applicant |
| `MODEL_MISCALIBRATION` | Large predicted-vs-realised probability gap |
| `OVER_ESCALATION` | Manual review despite a good outcome |
| `NO_ERROR` | No material error signal |

The attribution includes predicted probability, actual label, prediction error, decisive claims, evidence mismatches with source reliability, missing claims, and an action-correctness flag. Hard gate declines that are correct are not blamed on miscalibration.

Learning then applies:

- **Source reliability** — each matching evidence item adds `α += 0.5` when correct or `β += 2.0` when wrong; decisive errors add another `β += 0.75`. Reliability is the Beta posterior mean.
- **Rule weights** — applied rules move by an outcome gradient, clipped per step.
- **Calibration** — once at least four labelled outcomes exist, a regularised logistic fit updates slope/intercept, shrunk toward the prior for small samples.
- **State versioning** — every outcome writes a new engine state version and ledger event. Old traces keep the state version that produced them.

---

## Trace schema (abridged)

```json
{
  "schema_version": "decision-trace/v1",
  "trace_id": "trc_...",
  "generated_at": "2026-12-05T12:16:00Z",
  "case": { "id": "case_007", "name": "...", "applicant": "...", "region": "US-GA" },
  "engine": {
    "name": "AXIOM", "version": "1.0.0", "state_version": 7,
    "policy_id": "responsible-lending", "policy_version": 3,
    "calibration": { "slope": 0.3222, "intercept": -0.3967 }
  },
  "inputs_hash": "...",
  "evidence": [ { "id": "ev_credit_alpha", "claim": "credit_score", "value": 770,
                  "source": "bureau_alpha", "source_reliability": 0.8123,
                  "extraction_confidence": 0.96, "effective_reliability": 0.71,
                  "raw_ref": "...", "method": "...", "parents": [] } ],
  "evidence_graph": { "nodes": [], "edges": [], "claims": {}, "stats": {}, "warnings": [] },
  "claims": { "credit_score": { "value": 770, "status": "resolved_conflict",
                                "reliability": 0.71, "evidence_ids": [] } },
  "conflicts": [ { "claim": "credit_score", "severity": "high", "status": "unresolved",
                   "values": [], "resolution": { "confidence_gap": 0.0401,
                                                 "unresolved": true } } ],
  "missing_information": [],
  "reasoning_path": [],
  "score": { "raw": 5.6, "support_total": 7.0, "oppose_total": -1.4,
             "calibration_slope": 0.3222, "calibration_intercept": -0.3967 },
  "uncertainty": { "p_good": 0.6754, "p_good_interval_90": [0.52, 0.82],
                   "confidence": 0.815, "evidence_quality": 0.74,
                   "conflict_penalty": 0.15, "calibration_version": 7 },
  "policy_constraints": [ { "id": "P-CONF", "status": "fail", "effect": "ESCALATE" } ],
  "decision": { "outcome": "ESCALATE", "decided_by": "policy_gate", "gate_id": "P-CONF",
                "recommended_limit": null, "expected_loss_usd": null },
  "counterfactuals": [],
  "outcome": null,
  "hashes": { "inputs_hash": "...", "prev_trace_hash": "...", "trace_hash": "..." }
}
```

The full object is downloadable from the console or returned by `GET /api/decisions/{id}`.

---

## HTTP API

Start with `python3 run.py serve`. All responses are JSON except `/` and `/static/*`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Liveness + engine version |
| `GET` | `/api/overview` | Scenarios, latest decisions, metrics, sources, engine state, ledger tip |
| `GET` | `/api/scenarios` | Seeded decision queue |
| `GET` | `/api/decisions` | Recent decision summaries (100) |
| `POST` | `/api/decisions` | Run a decision: `{"scenario_id": "case_001"}` or `{"case": {...}, "evidence": [...]}` |
| `GET` | `/api/decisions/{id}` | Full trace + outcome + ground-truth template |
| `POST` | `/api/decisions/{id}/outcome` | Record `{"actual_outcome": "DEFAULT", "ground_truth": {...}, "notes": "..."}` |
| `GET` | `/api/metrics` | Outcome metrics, calibration bins, attribution counts, source state |
| `GET` | `/api/sources` | Source priors and current reliability |
| `GET` | `/api/ledger` | Recent ledger events + verification |
| `GET` | `/api/ledger/verify` | Verify the chain |
| `POST` | `/api/demo/run` | Reset + run the full learning demo |
| `POST` | `/api/reset` | Reset all state (destructive) |

Examples:

```bash
curl -s http://127.0.0.1:8000/api/overview | python3 -m json.tool

curl -s -X POST http://127.0.0.1:8000/api/decisions \
  -H 'Content-Type: application/json' \
  -d '{"scenario_id":"case_007"}'

curl -s -X POST http://127.0.0.1:8000/api/decisions/trc_.../outcome \
  -H 'Content-Type: application/json' \
  -d '{"actual_outcome":"DEFAULT","ground_truth":{"credit_score":656}}'

curl -s http://127.0.0.1:8000/api/ledger/verify | python3 -m json.tool
```

Custom decisions accept the same evidence shape as `axiom/scenarios.py`:

```json
{
  "case": {"id": "case_custom", "name": "Custom applicant", "region": "US-CA"},
  "evidence": [
    {"id": "ev_credit", "claim": "credit_score", "value": 720,
     "source": "bureau_alpha", "extraction_confidence": 0.95,
     "raw_ref": "bureau://alpha/report#score", "method": "structured feed",
     "observed_at": "2026-12-01T00:00:00Z"}
  ]
}
```

---

## Audit console

The console is a single-page audit workspace:

- **Decision queue** — seven seeded cases with last verdict, outcome, tags, and run/view actions.
- **Audit ledger** — every stored decision, colour-coded by outcome.
- **Trace view** — verdict and confidence, pipeline bar, six KPIs, evidence table, interactive evidence-graph SVG, conflict resolution panel, missing-information panel, reasoning waterfall, uncertainty interval and meters, policy gate list, decision and limit breakdown, threshold map, counterfactuals, outcome form or recorded outcome, and the raw JSON trace with copy/download.
- **Metrics rail** — Brier/accuracy/ECE/action accuracy, reliability diagram, learned source reliability, attribution counts, and engine version history.
- **Demo report modal** — before/after comparison, per-case attribution, source deltas, calibration change, recalibration Brier, and ledger status.

The layout is responsive. Below 1320 px the metrics rail becomes a slide-over opened by **Metrics**; below 760 px the sidebar is hidden and the main content stacks.

---

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Coverage includes:

- trace section completeness, input-hash stability, deterministic decisions
- trace hash recomputation and tamper detection
- conflict detection/resolution, source degradation → unresolved conflict → escalation
- derived DTI parent provenance, graph edge integrity
- missing-document and sanctions policy gates, clean-file gate pass
- outcome learning (source update, calibration, engine version), duplicate/unknown outcome rejection
- error attribution for decisive source mismatch and correct gate declines
- metrics shape and bounds
- hash-chain verification, payload tamper detection, reset semantics
- demo behaviour, fresh-case flip from `APPROVE` to `ESCALATE`
- HTTP API health, overview, static console, decide→inspect→outcome flow, 404s

The API tests start a real `ThreadingHTTPServer` on an ephemeral port and use `urllib`.

---

## Mapping to the brief

| Requirement | Where it lives |
|---|---|
| Decision engine | `engine.py` — banded scoring, calibration, thresholds, limits, counterfactuals |
| Evidence graph | `evidence.py` — nodes, typed edges, claim resolution, corroboration, conflicts |
| Confidence mechanism | `engine._quality`, `engine._confidence`, Beta source priors, interval and calibration |
| Full audit trail | trace JSON (`decision-trace/v1`) + hash chain + ledger |
| Evidence used | `evidence`, `claims`, `evidence_graph`, per-rule `evidence_ids` |
| Reasoning path | `reasoning_path` with applied/skipped rules and contributions |
| Uncertainty | `uncertainty` block: interval, quality, coverage, conflict penalty, interpretation |
| Conflicting evidence | `conflicts` with severity, values, gap, resolution rationale, status |
| Policy constraints | `policy_constraints` with pass/fail, effect, severity, gate reliability |
| Decision | `decision` with action, decider, gate, limits, expected loss, rationale |
| Post-decision outcome | `outcomes` table + `/outcome` endpoint + outcome card |
| Error attribution | `feedback.attribute_error` with ranked causes and evidence mismatches |
| Confidence updates | source Beta updates, weight gradient, calibration refit, versioned state |
| Working system | CLI, HTTP API, SQLite, browser console, demo, tests |

---

## Design notes and limitations

- **Banded additive model, not a learned classifier.** The goal is auditable reasoning, not state-of-the-art credit modelling. Every contribution is explainable. A production system would train a model and use this trace schema around it.
- **Small demo sample.** Six labelled outcomes are enough to demonstrate learning, not to validate calibration. Calibration only refits after four labelled outcomes and shrinks toward the prior.
- **Attribution is heuristic.** Cause scores encode plausible process causes; they are not causal estimates. In production, attribution would be validated against interventions and reviewer feedback.
- **Ground truth is per-claim.** Source learning only updates claims present in the `ground_truth` object. Missing ground truth means source priors stay put; calibration and rule weights still update when the outcome label is binary.
- **Counterfactuals are score-path only.** Policy gates are not re-run, and the trace says so. A gate-driven decision can have no counterfactual.
- **Hash chain is tamper-evident, not immutable.** It detects edits; it does not prevent someone with database access from rebuilding the chain. Anchor the tip externally for stronger guarantees.
- **Single-process local demo.** The server is threaded but unauthenticated. It binds to localhost by default and should not be exposed publicly. There is no CSRF protection, rate limiting, TLS, or user model.
- **Destructive demo/reset.** `run_demo` resets the configured database. Use `--ephemeral` or `--db` for experiments.
- **Fairness and regulation.** The seeded domain is illustrative. A real credit engine needs adverse-action reasons, disparate-impact testing, model risk management, data retention controls, and jurisdiction-specific compliance. AXIOM provides the audit substrate; it is not a compliance certification.

---

## Why this is the interesting part

Most decision systems can tell you *what* they decided. AXIOM can tell you:

1. which evidence was used, from which source, with what extraction quality and parent dependencies;
2. which rules fired, which were skipped, and how much each contributed;
3. where sources disagreed, how severe it was, and why one value won — or why none could;
4. what information was missing and whether that blocked the decision;
5. which hard policy constraints passed or overrode the score;
6. how confident the system was, calibrated against realised outcomes;
7. what minimal change would have flipped the verdict;
8. what actually happened, which cause best explains the error, and what the engine changed as a result;
9. a hash-linked record that an auditor can verify after the fact.

That is the difference between a prediction and an accountable decision.
