"""Does a real chat model help? Usage: python -m nightshift.evaluation.ai_check [--limit N]

A small, fixed set of incidents on their own seeds. The model gets exactly what it gets in the
dashboard: the case at the first diagnosis, through read-only tools. Its answer is compared
with the built-in one, case by case. Free tiers are small and may be shared, so the number of
requests is capped, they are spaced out, and the first rate limit ends the test.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from nightshift.ai.client import ChatModel, Message, ModelError, find_model
from nightshift.ai.investigator import ModelInvestigator
from nightshift.contracts import Clock
from nightshift.evaluation.parallel import run_all
from nightshift.evaluation.scenarios import Scenario, build
from nightshift.evaluation.simulate import HORIZON_TICKS
from nightshift.responder.agent import Responder
from nightshift.responder.investigator import BuiltInInvestigator, CaseFile, open_case
from nightshift.responder.runbook import UNKNOWN
from nightshift.sim.engine import Shop

SEED = 12_000_000
MODEL = "gemini-3.5-flash-lite"
OUT = Path(__file__).resolve().parents[2] / "results" / "ai.json"

#: Ordinary incidents, chosen by kind before any was run. Mixed, so a short run stays balanced.
ORDINARY = (
    "slow_query", "clock_skew", "network_delay", "bad_deploy", "slow_storage", "packet_loss",
)  # fmt: skip
#: Plus the first incidents where the rules are unsure. A second opinion matters most there.
UNSURE = 6
UNSURE_BELOW = 0.6
SEARCH = 320  # how many incidents to look through for them


class OutOfBudget(ModelError):
    """The test may not send any more requests."""


@dataclass
class Budget:
    """Counts, spaces out and limits requests to a model."""

    model: ChatModel
    limit: int
    pause: float = 7.0
    used: int = 0
    spent: bool = field(default=False)

    @property
    def name(self) -> str:
        return self.model.name

    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        if self.spent or self.used >= self.limit:
            self.spent = True
            raise OutOfBudget("the request limit of this test was reached")
        if self.used:
            time.sleep(self.pause)
        self.used += 1
        try:
            return self.model.reply(messages, tools)
        except ModelError as error:
            if "429" in str(error):
                self.spent = True
            raise


def is_right(group: str, truth: list[tuple[str, str]], component: str, cause: str) -> bool:
    if group == "novel":
        return cause == UNKNOWN
    return (component, cause) in truth


def pick() -> list[Scenario]:
    """The ordinary cases, then the pool that the unsure ones are taken from."""
    everything = [s for s in build("fresh", SEED) if s.group != "harmless"]
    ordinary = [next(s for s in everything if s.id.endswith(f"-{kind}")) for kind in ORDINARY]
    rest = [s for s in everything if s not in ordinary]
    order = np.random.default_rng(SEED).permutation(len(rest))[:SEARCH]
    return ordinary + [rest[int(i)] for i in order]


def first_case(scenario: Scenario) -> CaseFile | None:
    """The case as the dashboard would hand it over: at the moment of the first diagnosis."""
    shop = Shop(scenario.settings)
    responder = Responder(shop)
    clock = Clock(scenario.settings.start_hour)
    for tick in range(scenario.onset + HORIZON_TICKS):
        if tick == scenario.onset:
            for fault in scenario.faults:
                shop.inject(fault.kind, fault.component, fault.severity, fault.ramp)
        responder.observe(shop.step())
        incident = responder.incidents[-1] if responder.incidents else None
        if tick >= scenario.onset and incident and incident.diagnoses:
            return open_case(responder, incident, clock)
    return None


def cases() -> list[tuple[str, Scenario, CaseFile]]:
    scenarios = pick()
    found = list(zip(scenarios, run_all(first_case, scenarios), strict=True))
    ordinary = [("ordinary", s, c) for s, c in found[: len(ORDINARY)] if c]
    unsure = [
        ("unsure", s, c)
        for s, c in found[len(ORDINARY) :]
        if c and c.diagnosis and c.diagnosis.top and c.diagnosis.top.confidence < UNSURE_BELOW
    ][:UNSURE]
    mixed = []
    for i in range(max(len(ordinary), len(unsure))):
        mixed += ordinary[i : i + 1] + unsure[i : i + 1]
    return mixed


def compare(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    def count(some: list[dict[str, Any]]) -> dict[str, int]:
        own = [r for r in some if r["author"] == "AI model"]
        return {
            "asked": len(some),
            "answered": len(own),
            "rules_right": sum(r["rules_right"] for r in own),
            "model_right": sum(r["model_right"] for r in own),
            "corrected": sum(r["model_right"] and not r["rules_right"] for r in own),
            "broken": sum(r["rules_right"] and not r["model_right"] for r in own),
        }

    groups = {name: count([r for r in rows if r["set"] == name]) for name in ("ordinary", "unsure")}
    return {"all": count(rows), **groups}


def _save(out: Path, name: str, budget: Budget, rows: list[dict[str, Any]]) -> None:
    report = {
        "when": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "model": name,
        "seed": SEED,
        "requests": budget.used,
        "limit": budget.limit,
        "stopped_early": budget.spent,
        "counts": compare(rows),
        "cases": rows,
    }
    out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m nightshift.evaluation.ai_check")
    parser.add_argument("--limit", type=int, default=40, help="most requests to send")
    parser.add_argument("--cases", type=int, default=12, help="most incidents to ask about")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    try:
        # One named model. Without a name, a spare could step in, uncounted, halfway.
        found = find_model({"NIGHTSHIFT_MODEL": MODEL, **os.environ})
    except ModelError as error:
        sys.exit(str(error))
    if found is None:
        sys.exit("No key found. Set GEMINI_API_KEY, or see the README.")
    model = Budget(found, args.limit)
    investigator, rules = ModelInvestigator(model), BuiltInInvestigator()
    rows: list[dict[str, Any]] = []
    for name, scenario, case in cases()[: args.cases]:
        if model.spent:
            break
        before, started = model.used, time.monotonic()
        own, theirs = rules.investigate(case), investigator.investigate(case)
        assert case.diagnosis and case.diagnosis.top
        row = {
            "scenario": scenario.id,
            "set": name,
            "group": scenario.group,
            "truth": scenario.truth,
            "author": theirs.author,
            "rules": (own.component, own.cause, round(case.diagnosis.top.confidence, 3)),
            "model": (theirs.component, theirs.cause),
            "rules_right": is_right(scenario.group, scenario.truth, own.component, own.cause),
            "model_right": is_right(scenario.group, scenario.truth, theirs.component, theirs.cause),
            "requests": model.used - before,
            "seconds": round(time.monotonic() - started, 1),
            "opinion": asdict(theirs),
        }
        rows.append(row)
        _save(args.out, found.name, model, rows)  # after every case: answers cost quota
        print(f"{scenario.id:36s} {name:9s} rules {row['rules']} {row['rules_right']}  "
              f"model {row['model']} {row['model_right']}  [{theirs.author}] {theirs.note}",
              flush=True)  # fmt: skip
    print(json.dumps(compare(rows), indent=1), f"\n{model.used} requests")


if __name__ == "__main__":
    main()
