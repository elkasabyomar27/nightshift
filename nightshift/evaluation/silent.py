"""Usage: python -m nightshift.evaluation.silent

Splits bad releases and settings by what they left behind, from runs that were already scored. The
hard ones are missing from the change list and log nothing that hints at the cause. Scores nothing
new and runs no responder. Writes ``results/silent_changes.json``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nightshift.contracts import ChangeKind
from nightshift.evaluation.scenarios import Scenario, Split, build
from nightshift.evaluation.score import useless
from nightshift.evaluation.simulate import Run
from nightshift.sim.engine import Shop

RESULTS = Path(__file__).resolve().parents[2] / "results"
GROUPS = {"releases and settings": ("bad_deploy", "bad_config"), "slow releases": ("slow_deploy",)}
#: Split, and the recorded runs of versions 1, 2 and 3 on it.
SETS: dict[Split, tuple[str, str, str]] = {
    "fresh3": ("fresh3_v1_runs", "fresh3_v2_runs", "fresh3_runs"),
    "fresh": ("v2/fresh_old_runs", "v2/fresh_runs", "replay/fresh_runs"),
    "stress": ("stress_v1_runs", "stress_v2_runs", "stress_runs"),
}


class _Watched(Shop):
    quiet = False

    def _change_quietly(self, service: str, kind: ChangeKind) -> None:
        self.quiet = True
        super()._change_quietly(service, kind)


def left_behind(scenario: Scenario) -> tuple[bool, bool]:
    """Whether the faulty change is on the change list, and whether the fault logs a hint."""
    shop, fault = _Watched(scenario.settings), scenario.faults[0]
    for _ in range(scenario.onset):
        shop.step()
    shop.quiet = False
    shop.inject(fault.kind, fault.component, fault.severity, fault.ramp)
    return not shop.quiet, (fault.component, fault.kind) not in shop._telemetry._silent


def _runs(name: str) -> dict[str, Run]:
    lines = (RESULTS / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    return {row["scenario"]: Run(**_plain(row)) for row in map(json.loads, lines)}


def _plain(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k in Run.__dataclass_fields__}


def main() -> None:
    table: dict[str, Any] = {}
    for split, names in SETS.items():
        versions = [_runs(name) for name in names]
        singles = [s for s in build(split) if s.group == "single"]
        for title, kinds in GROUPS.items():
            ids: dict[str, list[str]] = {"all": [], "hard": []}
            for scenario in (s for s in singles if s.faults[0].kind in kinds):
                ids["all"].append(scenario.id)
                if left_behind(scenario) == (False, False):
                    ids["hard"].append(scenario.id)
            table.setdefault(split, {})[title] = {
                which: {
                    "n": len(chosen),
                    "fixed": [sum(v[i].fixed for i in chosen) for v in versions],
                    "useless": [sum(useless(v[i]) for i in chosen) for v in versions],
                }
                for which, chosen in ids.items()
            }
    path = RESULTS / "silent_changes.json"
    path.write_text(json.dumps(table, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(table, indent=1))


if __name__ == "__main__":
    main()
