"""Usage: python -m nightshift.evaluation dev | heldout [--seed N --why TEXT]

``dev`` may be run as often as you like. ``heldout`` refuses to run unless the responder and
simulator are committed, and adds a line to the ledger every time.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from nightshift.evaluation.parallel import run_all
from nightshift.evaluation.restart_baseline import restart_loudest
from nightshift.evaluation.scenarios import PLANS, build
from nightshift.evaluation.score import best_thresholds, compare, exact, rate, summarise
from nightshift.evaluation.simulate import Run, run_scenario

RESULTS = Path(__file__).resolve().parents[2] / "results"
FROZEN = (
    "nightshift/sim",
    "nightshift/responder",
    "nightshift/evaluation",
    "nightshift/contracts.py",
)


def _git(*args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=RESULTS.parent, capture_output=True, text=True, encoding="utf-8"
    )
    return done.stdout.strip()


def _failures(runs: list[Run]) -> list[dict[str, Any]]:
    rows = []
    for run in runs:
        right = exact(run, 1) or (run.group == "novel" and not run.detected)
        if not run.truth or (right and run.fixed):
            continue
        rows.append(
            {
                "scenario": run.scenario,
                "group": run.group,
                "truth": run.truth,
                "detected": run.detected,
                "guess": run.ranking[:3],
                "actions": run.actions,
                "fixed": run.fixed,
                "settings": run.settings,
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m nightshift.evaluation")
    parser.add_argument("split", choices=["dev", "heldout"])
    parser.add_argument("--seed", type=int, help="fresh seed range, if logic changed")
    parser.add_argument("--why", default="first and only planned run", help="recorded in the ledger")
    args = parser.parse_args()

    if args.split == "heldout" and _git("status", "--porcelain", "--", *FROZEN):
        sys.exit("Commit the simulator, responder and evaluation first; held-out needs a freeze.")

    scenarios = build(args.split, args.seed)
    runs = run_all(run_scenario, scenarios)
    faulty = [s for s in scenarios if s.group in ("single", "double")]
    restarted = run_all(restart_loudest, faulty)

    tuned = RESULTS / "thresholds.json"
    if args.split == "dev":
        tuned.write_text(json.dumps({"setting": best_thresholds(runs)}) + "\n", encoding="utf-8")
    setting = json.loads(tuned.read_text(encoding="utf-8"))["setting"]

    comparison = compare(runs, setting)
    comparison["restart_loudest_fixed"] = rate(restarted)
    report = {
        "split": args.split,
        "seed": args.seed or PLANS[args.split].seed,
        "commit": _git("rev-parse", "--short", "HEAD"),
        "when": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary": summarise(runs),
        "comparison": comparison,
        "failures": _failures(runs),
    }
    path = RESULTS / f"{args.split}.json"
    path.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    raw = RESULTS / f"{args.split}_runs.jsonl"
    keep = [{k: v for k, v in asdict(r).items() if k != "thresholds"} for r in runs]
    raw.write_text("".join(json.dumps(r) + "\n" for r in keep), encoding="utf-8")
    if args.split == "heldout":
        top1 = report["summary"]["all_known"]["top1"]
        line = {k: report[k] for k in ("when", "commit", "seed")} | {"top1": top1, "why": args.why}
        with (RESULTS / "heldout_ledger.jsonl").open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps(line) + "\n")
    _print(report)


def _print(report: dict[str, Any]) -> None:
    def show(value: Any) -> str:
        if isinstance(value, dict) and "hits" in value:
            if not value["n"]:
                return "-"
            span = f"{value['low']:.0%}-{value['high']:.0%}"
            return f"{value['value']:.1%} ({value['hits']}/{value['n']}, {span})"
        return str(value)

    print(f"{report['split']}  commit {report['commit']}  seed {report['seed']}")
    for group in ("all_known", "single", "double", "novel", "false_alarms", "per_harmless"):
        print(f"\n{group}")
        for key, value in report["summary"][group].items():
            print(f"  {key:26s} {show(value)}")
    print("\nper kind (n, detected, top1, top3, fixed)")
    for kind, row in report["summary"]["per_kind"].items():
        cells = " ".join(f"{row[k]:3d}" for k in ("n", "detected", "top1", "top3", "fixed"))
        print(f"  {kind:22s} {cells}  {row['mistaken_for'] or ''}")
    print("\ncomparison")
    for row in report["comparison"]["ranking"]:
        print(
            f"  {row['name']:26s} exact {show(row['exact_top1']):28s} "
            f"component {show(row['component_top1']):28s} top3 {show(row['component_top3'])}"
        )
    for key, value in report["comparison"]["thresholds"].items():
        print(f"  thresholds {key:26s} {show(value)}")
    print(f"  restart loudest, fixed     {show(report['comparison']['restart_loudest_fixed'])}")
    print("\ncalibration", report["summary"]["calibration"])


if __name__ == "__main__":
    main()
