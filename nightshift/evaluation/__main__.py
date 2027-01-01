"""Usage: python -m nightshift.evaluation tune | stress | fresh3 [--seed N --why TEXT] [--old]

``tune`` and ``stress`` (and version 1's ``dev``) may be run as often as you like. The held-out
splits, ``fresh3`` and the spent ``fresh`` and ``heldout``, refuse to run unless the responder and
simulator are committed, and add a line to the ledger every time. ``fresh3`` always scores the
responders of versions 1 and 2 too, on the same incidents; ``--old`` does that for any split.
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
from nightshift.evaluation.score import best_thresholds, compare, exact, rate, said_unknown, summarise
from nightshift.evaluation.simulate import Run, run_scenario
from nightshift.evaluation.versions import VERSIONS, run_old
from nightshift.evaluation.versus import side_by_side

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
        right = exact(run, 1) or (run.group == "novel" and (not run.detected or said_unknown(run)))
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
    parser.add_argument("split", choices=["dev", "tune", "stress", "heldout", "fresh", "fresh3"])
    parser.add_argument("--seed", type=int, help="fresh seed range, if logic changed")
    parser.add_argument("--why", default="first and only planned run", help="recorded in the ledger")
    parser.add_argument("--old", action="store_true", help="score versions 1 and 2 as well")
    args = parser.parse_args()
    unseen = args.split in ("heldout", "fresh", "fresh3")

    if unseen and _git("status", "--porcelain", "--", *FROZEN):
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
    _save(args.split, report, runs)
    if unseen:  # before anything else can fail: every look must be on record
        top1 = report["summary"]["all_known"]["top1"]
        line = {k: report[k] for k in ("when", "split", "commit", "seed")}
        line |= {"top1": top1, "why": args.why}
        with (RESULTS / "heldout_ledger.jsonl").open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps(line) + "\n")
    if args.split == "fresh3" or args.old:
        plain = dict(report)
        for name, commit in VERSIONS.items():
            before = run_old(args.split, args.seed, commit)
            old = {**plain, "commit": commit, "summary": summarise(before),
                   "comparison": compare(before, setting), "failures": _failures(before)}  # fmt: skip
            _save(f"{args.split}_{name}", old, before)
            report[f"versus_{name}"] = side_by_side(old["summary"], report["summary"])
            _save(args.split, report, runs)
            _print(old)
    _print(report)


def _save(name: str, report: dict[str, Any], runs: list[Run]) -> None:
    path = RESULTS / f"{name}.json"
    path.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    keep = [{k: v for k, v in asdict(r).items() if k != "thresholds"} for r in runs]
    lines = "".join(json.dumps(r) + "\n" for r in keep)
    (RESULTS / f"{name}_runs.jsonl").write_text(lines, encoding="utf-8")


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
    if restarted := report["comparison"].get("restart_loudest_fixed"):
        print(f"  restart loudest, fixed     {show(restarted)}")
    for name in VERSIONS:
        print(f"\nagainst {name}")
        for row in report.get(f"versus_{name}", []):
            clear = "" if row["clear"] is None else " clear" if row["clear"] else " within noise"
            print(f"  {row['label']:58s} {row['old']:8} -> {row['new']:8}  {row['verdict']}{clear}")
    for key in ("calibration", "confidence", "calibration_all", "confidence_all", "novel_by_kind"):
        print(f"\n{key}", report["summary"][key])


if __name__ == "__main__":
    main()
