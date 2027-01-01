"""Builds the practice and held-out scenarios. Fully determined by split and index.

Version 1 used train, dev and heldout. Version 2 used learn, calibrate, tune and fresh.
Version 3 uses learn, calibrate, tune, stress and fresh3.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

import numpy as np

from nightshift.contracts import SERVICES, ChangeKind
from nightshift.sim.engine import ShopSettings
from nightshift.sim.faults import APPS, FAULTS, HARMLESS, KNOWN_KINDS

Split = Literal["train", "dev", "heldout", "learn", "calibrate", "tune", "fresh", "stress", "fresh3"]
Group = Literal["single", "double", "harmless", "novel"]

WARMUP_TICKS = 70


@dataclass(frozen=True, slots=True)
class PlannedFault:
    kind: str
    component: str
    severity: float
    ramp: int


@dataclass(frozen=True, slots=True)
class Scenario:
    id: str
    group: Group
    settings: ShopSettings
    onset: int
    faults: tuple[PlannedFault, ...] = ()
    harmless: str = ""
    harmless_ticks: int = 0
    harmless_size: float = 0.0
    #: A known cause the responder is made to forget, so that it meets an unknown fault.
    hidden: str = ""
    #: A harmless change on the faulty service just before the fault: (kind, listed, ticks before).
    coincidence: tuple[ChangeKind, bool, int] | None = None

    @property
    def truth(self) -> list[tuple[str, str]]:
        return [(f.component, f.kind) for f in self.faults]


@dataclass(frozen=True, slots=True)
class SplitPlan:
    """The ranges a split draws from. Held-out reaches beyond dev on every axis."""

    seed: int
    per_kind: int
    doubles: int
    per_harmless: int
    per_novel: int
    severity: tuple[float, float]
    base_rps: tuple[float, float]
    noise: tuple[float, float]
    log_loss: tuple[float, float]
    scrape_loss: tuple[float, float]
    ramp: tuple[int, int]
    quiet_chance: float
    log_style: Literal["a", "b"]
    decoys: float
    telltale: float
    red_herrings: float
    unrecorded: float
    novel_kinds: tuple[str, ...] = ("clock_skew", "descriptor_exhaustion")
    reading_loss: float = 0.04
    per_hidden: int = 0  # practice at unknown faults: this many of every known kind


PLANS: dict[Split, SplitPlan] = {
    # "train" and "dev" share settings: weights are learned on the first, choices made on the second.
    "train": SplitPlan(
        1_000_000, 24, 0, 0, 0, (0.15, 1.0), (170, 230), (0.8, 1.2), (0.0, 0.15),
        (0.0, 0.03), (1, 6), 0.08, "a", 0.006, 0.6, 0.012, 0.15,
    ),
    "dev": SplitPlan(
        2_000_000, 8, 30, 6, 0, (0.15, 1.0), (170, 230), (0.8, 1.2), (0.0, 0.15),
        (0.0, 0.03), (1, 6), 0.08, "a", 0.006, 0.6, 0.012, 0.15,
    ),
    "heldout": SplitPlan(
        7_000_000, 12, 48, 12, 12, (0.0, 1.0), (130, 280), (0.8, 1.6), (0.05, 0.35),
        (0.0, 0.08), (1, 14), 0.15, "b", 0.012, 0.5, 0.02, 0.25,
    ),
    # Version 2 practice: wider than dev, narrower than held-out, old log wording.
    "learn": SplitPlan(
        3_000_000, 60, 420, 0, 0, (0.03, 1.0), (140, 260), (0.8, 1.5), (0.0, 0.3),
        (0.0, 0.06), (1, 12), 0.12, "a", 0.010, 0.5, 0.017, 0.2,
    ),
    "calibrate": SplitPlan(
        4_000_000, 24, 120, 0, 0, (0.03, 1.0), (140, 260), (0.8, 1.5), (0.0, 0.3),
        (0.0, 0.06), (1, 12), 0.12, "a", 0.010, 0.5, 0.017, 0.2,
    ),
    "tune": SplitPlan(
        5_000_000, 12, 100, 20, 0, (0.03, 1.0), (140, 260), (0.8, 1.5), (0.0, 0.3),
        (0.0, 0.06), (1, 12), 0.12, "a", 0.010, 0.5, 0.017, 0.2, per_hidden=6,
    ),
    # Version 2 held-out: the ranges of version 1's, more runs, two more unknown kinds.
    "fresh": SplitPlan(
        11_000_000, 24, 120, 24, 24, (0.0, 1.0), (130, 280), (0.8, 1.6), (0.05, 0.35),
        (0.0, 0.08), (1, 14), 0.15, "b", 0.012, 0.5, 0.02, 0.25,
        novel_kinds=("clock_skew", "descriptor_exhaustion", "slow_storage", "connection_quota"),
    ),
}  # fmt: skip
# Version 3 held-out: the same ranges again, on seeds that no version has met.
PLANS["fresh3"] = replace(PLANS["fresh"], seed=13_000_000, reading_loss=0.08)
# Practice at the two things version 3 is about. Built by ``_stress``, not by the counts.
PLANS["stress"] = replace(PLANS["tune"], seed=6_000_000)

SILENT_KINDS = ("bad_deploy", "slow_deploy", "bad_config")
SILENT_EACH = 40
COINCIDENCE_EACH = 4  # for every kind of fault, kind of change, and listed or not


def build(split: Split, seed: int | None = None) -> list[Scenario]:
    plan = PLANS[split]
    base = plan.seed if seed is None else seed
    if split == "stress":
        return _stress(plan, base)
    rows: list[Scenario] = []

    def add(
        group: Group, name: str, kinds: tuple[str, ...] = (), harmless: str = "", hidden: str = ""
    ) -> None:
        index = len(rows)
        rng = np.random.default_rng([base, index])
        settings = _settings(plan, rng, base + index)
        faults = _faults(plan, rng, kinds)
        rows.append(
            Scenario(
                id=f"{split}-{index:03d}-{name}",
                group=group,
                settings=settings,
                onset=WARMUP_TICKS + int(rng.integers(0, 60)),
                faults=faults,
                harmless=harmless,
                harmless_ticks=_harmless_ticks(harmless, rng),
                harmless_size=float(rng.uniform(0.3, 1.0)),
                hidden=hidden,
            )
        )

    for kind in KNOWN_KINDS:
        for _ in range(plan.per_kind):
            add("single", kind, (kind,))
    pairs = np.random.default_rng([base, 999_999])
    for _ in range(plan.doubles):
        a, b = pairs.choice(len(KNOWN_KINDS), size=2, replace=False)
        add("double", "double", (KNOWN_KINDS[int(a)], KNOWN_KINDS[int(b)]))
    for harmless in HARMLESS:
        for _ in range(plan.per_harmless):
            add("harmless", harmless, harmless=harmless)
    for kind in plan.novel_kinds:
        for _ in range(plan.per_novel):
            add("novel", kind, (kind,))
    for kind in KNOWN_KINDS:
        for _ in range(plan.per_hidden):
            add("novel", f"hidden-{kind}", (kind,), hidden=kind)
    return rows


def _stress(plan: SplitPlan, base: int) -> list[Scenario]:
    """Changes that left no trace but the reading, and faults that only look like a change."""
    rows: list[Scenario] = []

    def add(
        group: Group, name: str, kind: str, hidden: str = "",
        change: tuple[ChangeKind, bool] | None = None,
    ) -> None:  # fmt: skip
        index = len(rows)
        rng = np.random.default_rng([base, index])
        settings = _settings(plan, rng, base + index)
        faults = _faults(plan, rng, (kind,))
        while change and faults[0].component not in APPS:
            faults = _faults(plan, rng, (kind,))
        onset = WARMUP_TICKS + int(rng.integers(0, 60))
        if change is None:
            settings = replace(settings, telltale=0.0, unrecorded=1.0)
        before = (*change, int(rng.integers(0, 9))) if change else None
        name = f"stress-{index:03d}-{name}"
        rows.append(Scenario(name, group, settings, onset, faults, hidden=hidden, coincidence=before))

    for kind in SILENT_KINDS:
        for _ in range(SILENT_EACH):
            add("single", f"silent-{kind}", kind)
    strangers = [k for k in KNOWN_KINDS if k not in SILENT_KINDS and set(FAULTS[k].targets) & set(APPS)]
    changes: tuple[tuple[ChangeKind, bool], ...] = (
        ("deploy", True), ("deploy", False), ("config", True), ("config", False),
    )  # fmt: skip
    for kind in strangers:
        for change in changes:
            for _ in range(COINCIDENCE_EACH):
                name = f"hidden-{kind}-{change[0]}-{'listed' if change[1] else 'unlisted'}"
                add("novel", name, kind, hidden=kind, change=change)
    return rows


def _settings(plan: SplitPlan, rng: np.random.Generator, seed: int) -> ShopSettings:
    quiet = tuple(s for s in SERVICES if rng.random() < plan.quiet_chance / 2)
    return ShopSettings(
        seed=seed,
        start_hour=float(rng.uniform(0, 24)),
        base_rps=float(rng.uniform(*plan.base_rps)),
        noise=float(rng.uniform(*plan.noise)),
        log_style=plan.log_style,
        log_loss=float(rng.uniform(*plan.log_loss)),
        scrape_loss=float(rng.uniform(*plan.scrape_loss)),
        quiet_logs=quiet,
        decoy_changes=plan.decoys,
        telltale=plan.telltale,
        red_herrings=plan.red_herrings,
        unrecorded=plan.unrecorded,
        reading_loss=plan.reading_loss,
    )


def _faults(
    plan: SplitPlan, rng: np.random.Generator, kinds: tuple[str, ...]
) -> tuple[PlannedFault, ...]:
    planned: list[PlannedFault] = []
    for kind in kinds:
        targets = FAULTS[kind].targets
        planned.append(
            PlannedFault(
                kind,
                targets[int(rng.integers(len(targets)))],
                float(rng.uniform(*plan.severity)),
                int(rng.integers(plan.ramp[0], plan.ramp[1] + 1)),
            )
        )
    return tuple(planned)


def _harmless_ticks(harmless: str, rng: np.random.Generator) -> int:
    if harmless == "brief_blip":
        return 1
    if harmless == "small_cache_flush":
        return 2
    return int(rng.integers(30, 90))
