#!/usr/bin/env python3
"""AXIOM command line interface.

    python3 run.py serve            # audit console on http://127.0.0.1:8000
    python3 run.py demo             # run the full learning demo, write demo_report.json
    python3 run.py decide case_001  # run one scenario and print the audit summary
    python3 run.py scenarios        # list the seeded decision queue
    python3 run.py metrics          # outcome metrics for the current database
    python3 run.py verify           # verify the hash-chained audit ledger
    python3 run.py reset --yes      # clear decisions, outcomes, learning and ledger
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from axiom.demo import run_demo
from axiom.engine import DecisionEngine
from axiom.feedback import compute_metrics
from axiom.scenarios import SCENARIOS, get_scenario
from axiom.store import Store

ROOT = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------
BOLD = "\033[1m"
DIM = "\033[2m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
BLUE = "\033[34m"
CYAN = "\033[36m"
RESET = "\033[0m"

ACTION_COLORS = {
    "APPROVE": GREEN,
    "APPROVE_WITH_CONDITIONS": YELLOW,
    "ESCALATE": BLUE,
    "REQUEST_MORE_INFO": CYAN,
    "DECLINE": RED,
}


def color(text, code, enabled):
    return "{}{}{}".format(code, text, RESET) if enabled else str(text)


def hr(char="─", width=78):
    return char * width


def money(value):
    if value is None:
        return "—"
    return "${:,.0f}".format(value)


def pct(value, digits=1):
    if value is None:
        return "—"
    return "{:.{}f}%".format(value * 100, digits)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def cmd_serve(args):
    from axiom.server import serve

    serve(host=args.host, port=args.port, db_path=args.db)


def cmd_demo(args):
    path = args.db
    if args.ephemeral:
        path = Path(tempfile.mkdtemp(prefix="axiom-demo-")) / "demo.db"
    store = Store(path)
    engine = DecisionEngine(store)

    print(color("\nAXIOM · self-auditing decision engine", BOLD, args.color))
    print(color("Outcome-feedback demo", DIM, args.color))
    print(hr())
    print("Database: {}".format(store.path))
    print("Run: 6 historical cases → outcomes → attribution → learning → fresh conflict case")
    print(hr())

    report = run_demo(store, engine, reset=True)

    for i, step in enumerate(report["steps"], 1):
        verdict = color("{:>19}".format(step["decision"]),
                        ACTION_COLORS.get(step["decision"], RESET), args.color)
        print("\n{}. {}  {}".format(i, color(step["case_name"], BOLD, args.color), verdict))
        print("   p(good) {:.3f} · confidence {:.2f} · outcome {} · engine v{}".format(
            step["p_good"], step["confidence"], step["actual_outcome"],
            step["state_version_after"]))
        print("   attribution: {} — {}".format(
            color(step["attribution"], YELLOW, args.color), step["attribution_summary"]))
        if step["source_updates"]:
            moves = ", ".join("{} {:.2f}→{:.2f}".format(
                u["source_id"], u["before"], u["after"]) for u in step["source_updates"][:4])
            print("   sources: {}".format(moves))
        else:
            print("   sources: unchanged")
        if step["weight_updates"]:
            print("   rule weights updated: {}".format(step["weight_updates"]))

    fresh = report.get("fresh_case")
    if fresh:
        pre, post = fresh["pre_learning"], fresh["post_learning"]
        print("\n" + hr())
        print(color("FRESH CONFLICT CASE · {}".format(fresh["case_name"]), BOLD, args.color))
        print("Before learning: {}  p(good) {:.3f}  confidence {:.2f}".format(
            color(pre["decision"], ACTION_COLORS.get(pre["decision"], RESET), args.color),
            pre["p_good"], pre["confidence"]))
        print("After learning:  {}  p(good) {:.3f}  confidence {:.2f}".format(
            color(post["decision"], ACTION_COLORS.get(post["decision"], RESET), args.color),
            post["p_good"], post["confidence"]))
        for c in pre["conflicts"]:
            print("   conflict {} · {} · confidence gap {:.3f}".format(
                c["claim"], c["status"], c["gap"]))
        for c in post["conflicts"]:
            print("   conflict {} · {} · confidence gap {:.3f}".format(
                c["claim"], c["status"], c["gap"]))
        if fresh["decision_changed"]:
            print(color("   → learning changed the decision.", GREEN, args.color))
        else:
            print(color("   → decision stable (learning still shifted probability).",
                        YELLOW, args.color))
    else:
        pre = post = None

    metrics = report["metrics"]
    print("\n" + hr())
    print(color("METRICS ({} labelled outcomes)".format(metrics["n_outcomes"]), BOLD, args.color))
    print("   Brier {:.4f} · log loss {:.4f} · accuracy {} · action accuracy {}".format(
        metrics["brier"] or 0.0, metrics["log_loss"] or 0.0,
        pct(metrics["accuracy"]), pct(metrics["action_accuracy"])))
    print("   ECE {} · calibration {} → {}".format(
        pct(metrics["ece"]),
        json.dumps(report["calibration"]["before"]),
        json.dumps(report["calibration"]["after"])))
    recal = report.get("recalibration") or {}
    if recal.get("brier_before") is not None and recal.get("brier_after") is not None:
        print("   recalibration on {} samples: Brier {:.4f} → {:.4f} (retrospective)".format(
            recal.get("samples", 0), recal["brier_before"], recal["brier_after"]))
    if report["source_deltas"]:
        print("   largest source moves:")
        for delta in report["source_deltas"][:5]:
            print("     {:<18} {:.3f} → {:.3f}  ({:+.3f})".format(
                delta["name"], delta["before"], delta["after"], delta["delta"]))

    ledger = report["ledger"]
    print("\n   ledger: {} · {} events · tip {}".format(
        color("VALID" if ledger["valid"] else "INVALID",
              GREEN if ledger["valid"] else RED, args.color),
        ledger["events"], ledger.get("tip", "—")[:16]))
    print("   engine versions: {}".format(
        ", ".join("v{}".format(s["version"]) for s in report["engine_versions"])))

    out = Path(args.json) if args.json else (ROOT / "demo_report.json")
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\nReport written to {}".format(out))
    if not args.ephemeral:
        print(color("Tip: open the console with `python3 run.py serve` to inspect these traces.",
                    DIM, args.color))
    print()
    return 0 if ledger["valid"] else 1


def cmd_decide(args):
    store = Store(args.db)
    engine = DecisionEngine(store)
    scenario = get_scenario(args.scenario_id)
    if not scenario:
        print("Unknown scenario '{}'. Available: {}".format(
            args.scenario_id, ", ".join(s["id"] for s in SCENARIOS)), file=sys.stderr)
        return 2

    trace = engine.decide(
        scenario["case"], scenario["evidence"],
        prev_trace_hash=store.latest_trace_hash(), scenario_id=scenario["id"],
    )
    store.save_decision(trace)
    d, u = trace["decision"], trace["uncertainty"]

    print(color("\n{} · {}".format(trace["case"]["name"], scenario["id"]), BOLD, args.color))
    print(hr())
    print("Decision        {}{}".format(
        color(d["outcome"], ACTION_COLORS.get(d["outcome"], RESET), args.color),
        "  (gate {})".format(d["gate_id"]) if d.get("gate_id") else ""))
    print("p(good)         {:.4f}   90% CI {:.3f}–{:.3f}".format(
        u["p_good"], u["p_good_interval_90"][0], u["p_good_interval_90"][1]))
    print("Confidence      {}".format(pct(u["confidence"])))
    print("Evidence        {} items · {} claims · quality {}".format(
        trace["evidence_graph"]["stats"]["evidence_count"],
        len(trace["claims"]), pct(u["evidence_quality"])))
    print("Conflicts       {} ({} unresolved)".format(
        len(trace["conflicts"]),
        len([c for c in trace["conflicts"] if c["status"] == "unresolved"])))
    print("Missing         {} required · {} optional".format(
        u["missing_required"], u["missing_optional"]))
    print("Limit           {} → {}".format(money(d.get("current_limit")),
                                           money(d.get("recommended_limit"))))
    print("Expected loss   {}".format(money(d.get("expected_loss_usd"))))
    print("\nRationale\n  {}".format(d["rationale"]))

    applied = [s for s in trace["reasoning_path"] if s["status"] == "applied"]
    print("\nReasoning path ({} applied)".format(len(applied)))
    for step in applied:
        sign = "+" if step["contribution"] >= 0 else "−"
        print("  {:<34} {:>14}  {:>6}  {}{:.2f}".format(
            step["rule"][:34], step["display"][:14], step["band"],
            sign, abs(step["contribution"])))

    failed = [g for g in trace["policy_constraints"] if g["status"] == "fail"]
    print("\nPolicy gates     {} passed · {} failed".format(
        len(trace["policy_constraints"]) - len(failed), len(failed)))
    for gate in failed:
        print("  ✗ {} — {}".format(gate["id"], gate["detail"]))

    print("\nTrace")
    print("  id       {}".format(trace["trace_id"]))
    print("  hash     {}".format(trace["hashes"]["trace_hash"]))
    print("  prev     {}".format(trace["hashes"]["prev_trace_hash"]))
    print("  state    v{} · policy {} v{}".format(
        trace["engine"]["state_version"], trace["engine"]["policy_id"],
        trace["engine"]["policy_version"]))
    print("\nSaved. View it with `python3 run.py serve` or export with the API.\n")
    return 0


def cmd_scenarios(args):
    store = Store(args.db)
    latest = {}
    for decision in store.list_decisions(200):
        latest.setdefault(decision["case_id"], decision)
    print(color("\nAXIOM decision queue", BOLD, args.color))
    print(hr())
    for scenario in SCENARIOS:
        last = latest.get(scenario["id"])
        kind = "historical" if scenario.get("outcome") else "fresh"
        status = last["decision"] if last else "not run"
        print("  {:<9} {:<26} {:<11} {}".format(
            scenario["id"], scenario["name"][:26], kind, status))
    print()
    return 0


def cmd_metrics(args):
    store = Store(args.db)
    metrics = compute_metrics(store)
    print(color("\nOutcome metrics", BOLD, args.color))
    print(hr())
    for key in ("n_outcomes", "n_labelled", "brier", "log_loss", "accuracy",
                "action_accuracy", "ece"):
        print("  {:<17} {}".format(key, metrics.get(key)))
    print("\n  calibration bins")
    for b in metrics.get("calibration_bins", []):
        if b["n"]:
            print("    {:.1f}–{:.1f}  n={}  avg p={:.2f}  observed={:.2f}".format(
                b["lo"], b["hi"], b["n"], b["avg_p"], b["actual_rate"]))
    print("\n  attribution counts")
    for code, n in (metrics.get("attribution_counts") or {}).items():
        print("    {:<24} {}".format(code, n))
    print()
    return 0


def cmd_verify(args):
    store = Store(args.db)
    result = store.verify_ledger()
    print("\nLedger verification")
    print(hr())
    print("  valid    {}".format(color("YES" if result["valid"] else "NO",
                                      GREEN if result["valid"] else RED, args.color)))
    print("  events   {}".format(result["events"]))
    print("  tip      {}".format(result.get("tip")))
    for problem in result.get("problems", []):
        print("  problem  {}".format(problem))
    print()
    return 0 if result["valid"] else 1


def cmd_reset(args):
    store = Store(args.db)
    if not args.yes:
        print("Refusing to reset {} without --yes.".format(store.path), file=sys.stderr)
        return 2
    store.reset()
    print("Reset {}. Baseline source priors and engine v1 restored.".format(store.path))
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=argparse.SUPPRESS,
                        help="SQLite path (default: data/axiom.db, or $AXIOM_DB)")
    common.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS,
                        help="disable ANSI color")

    parser = argparse.ArgumentParser(
        prog="run.py",
        description="AXIOM — a self-auditing decision engine.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--db", default=None,
                        help="SQLite path (default: data/axiom.db, or $AXIOM_DB)")
    parser.add_argument("--no-color", action="store_true", help="disable ANSI color")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="start the HTTP API + audit console",
                           parents=[common])
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    demo = sub.add_parser("demo", help="run the outcome-feedback learning demo",
                          parents=[common])
    demo.add_argument("--json", default=None, help="report output path (default: demo_report.json)")
    demo.add_argument("--ephemeral", action="store_true",
                      help="use a throwaway database instead of the configured one")

    decide = sub.add_parser("decide", help="run one scenario and print its audit summary",
                            parents=[common])
    decide.add_argument("scenario_id")

    sub.add_parser("scenarios", help="list seeded scenarios and their last verdict",
                   parents=[common])
    sub.add_parser("metrics", help="print outcome metrics", parents=[common])
    sub.add_parser("verify", help="verify the audit ledger", parents=[common])

    reset = sub.add_parser("reset", help="clear all decisions, outcomes and learning",
                           parents=[common])
    reset.add_argument("--yes", action="store_true", help="confirm destructive reset")

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.color = (not args.no_color) and sys.stdout.isatty()
    if not args.command:
        build_parser().print_help()
        return 0
    handlers = {
        "serve": cmd_serve,
        "demo": cmd_demo,
        "decide": cmd_decide,
        "scenarios": cmd_scenarios,
        "metrics": cmd_metrics,
        "verify": cmd_verify,
        "reset": cmd_reset,
    }
    try:
        return handlers[args.command](args)
    except KeyboardInterrupt:
        print("\ninterrupted")
        return 130
    except Exception as exc:  # keep the CLI friendly instead of dumping a traceback
        print("error: {}".format(exc), file=sys.stderr)
        if getattr(args, "debug", False):
            raise
        return 1


if __name__ == "__main__":
    sys.exit(main())
