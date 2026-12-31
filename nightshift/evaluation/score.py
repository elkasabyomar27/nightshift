"""Turns runs into the numbers defined in PLAN.md."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from nightshift.contracts import TICK_SECONDS
from nightshift.evaluation.simulate import Run

Json = dict[str, Any]


def rate(hits: Iterable[bool]) -> Json:
    """Share with a 95 % Wilson interval, which stays sensible near 0 and 1."""
    values = list(hits)
    n, k = len(values), sum(values)
    if n == 0:
        return {"value": None, "hits": 0, "n": 0, "low": None, "high": None}
    p, z = k / n, 1.96
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return {
        "value": round(p, 4), "hits": k, "n": n,
        "low": round(max(0.0, centre - half), 4), "high": round(min(1.0, centre + half), 4),
    }  # fmt: skip


def percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)]


def same_place(guess: str, truth: str) -> bool:
    """Component match. For a link fault, naming either end is good enough."""
    return guess == truth or guess in truth.split("->") or truth in guess.split("->")


def exact(run: Run, k: int) -> bool:
    return any((c, kind) in run.truth for c, kind, _ in run.ranking[:k])


def placed(run: Run, k: int) -> bool:
    places = list(dict.fromkeys(c for c, _, _ in run.ranking))[:k]
    return any(same_place(p, t) for p in places for t, _ in run.truth)


def both_found(run: Run, k: int = 3) -> bool:
    top = {(c, kind) for c, kind, _ in run.ranking[:k]}
    return all(t in top for t in run.truth)


def said_unknown(run: Run) -> bool:
    return bool(run.ranking) and run.ranking[0][1] == "unknown"


def useless(run: Run, unattended: bool = False) -> bool:
    """Whether any fix ran that removed no fault, optionally only those nobody approved."""
    return any(not helped and not (unattended and ok) for _, _, ok, helped in run.actions)


def right(run: Run) -> bool:
    """The first answer was correct. For an unknown fault that means saying "unknown"."""
    return said_unknown(run) if run.group == "novel" else exact(run, 1)


def summarise(runs: list[Run]) -> Json:
    single = [r for r in runs if r.group == "single"]
    double = [r for r in runs if r.group == "double"]
    novel = [r for r in runs if r.group == "novel"]
    harmless = [r for r in runs if r.group == "harmless"]
    known = single + double
    return {
        "counts": {"single": len(single), "double": len(double), "harmless": len(harmless),
                   "novel": len(novel), "total": len(runs)},
        "single": _diagnosis(single),
        "double": {**_diagnosis(double), "both_in_top3": rate(both_found(r) for r in double)},
        "all_known": _diagnosis(known),
        "novel": {
            "detected": rate(r.detected for r in novel),
            "right_component": rate(placed(r, 1) for r in novel),
            "admitted_unknown": rate(said_unknown(r) for r in novel),
            "acted_anyway": rate(any(not a[2] for a in r.actions) for r in novel),
            "handed_over": rate(r.escalated for r in novel),
            "useless_unattended": rate(useless(r, unattended=True) for r in novel),
            "useless_any": rate(useless(r) for r in novel),
            "asked_approval": rate(r.asked_approval for r in novel),
        },
        "novel_by_kind": {
            kind: {
                "right_component": rate(placed(r, 1) for r in rows),
                "admitted_unknown": rate(said_unknown(r) for r in rows),
                "useless_unattended": rate(useless(r, unattended=True) for r in rows),
                "useless_any": rate(useless(r) for r in rows),
            }
            for kind, rows in _by(novel, lambda r: r.truth[0][1]).items()
        },
        "false_alarms": _false_alarms(runs, harmless),
        "per_kind": _per_kind(single + [r for r in novel if "-hidden-" not in r.scenario]),
        "per_harmless": {
            name: rate(r.false_alarms > 0 for r in rows)
            for name, rows in _by(harmless, lambda r: r.harmless).items()
        },
        "calibration": _calibration(known),
        "confidence": _confidence(known),
        "calibration_all": _calibration(known + novel),
        "confidence_all": _confidence(known + novel),
    }  # fmt: skip


def compare(runs: list[Run], thresholds: str) -> Json:
    """Nightshift next to the baselines, on the same incidents."""
    known = [r for r in runs if r.group in ("single", "double")]
    harmless = [r for r in runs if r.group == "harmless"]
    ranking: list[Json] = [
        {
            "name": "Nightshift",
            "exact_top1": rate(exact(r, 1) for r in known),
            "component_top1": rate(placed(r, 1) for r in known),
            "component_top3": rate(placed(r, 3) for r in known),
        }
    ]
    names = list(dict.fromkeys(n for r in known for n in r.alternatives))
    for name in names:
        guesses = [r.alternatives.get(name, []) for r in known]
        places = [list(dict.fromkeys(c for c, _ in g)) for g in guesses]
        blames_only = not name.startswith("without")
        ranking.append(
            {
                "name": name,
                "exact_top1": None
                if blames_only
                else rate(any(x in r.truth for x in g[:1]) for r, g in zip(known, guesses, strict=True)),
                "component_top1": rate(_hit(p[:1], r) for r, p in zip(known, places, strict=True)),
                "component_top3": rate(_hit(p[:3], r) for r, p in zip(known, places, strict=True)),
            }
        )
    seconds = [t for r in known if (t := r.thresholds[thresholds][0]) is not None]
    days = sum(r.ticks_without_fault for r in runs) * TICK_SECONDS / 86_400
    return {
        "ranking": ranking,
        "thresholds": {
            "setting": thresholds,
            "detected": rate(r.thresholds[thresholds][0] is not None for r in known),
            "detect_median_s": percentile(seconds, 0.5),
            "false_alarms_per_day": round(sum(r.thresholds[thresholds][1] for r in runs) / days, 2),
            "harmless_runs_with_alarm": rate(r.thresholds[thresholds][1] > 0 for r in harmless),
        },
    }


def _hit(places: list[str], run: Run) -> bool:
    return any(same_place(p, t) for p in places for t, _ in run.truth)


def best_thresholds(runs: list[Run]) -> str:
    """Tuned on dev: share of incidents caught minus share of runs with a false alarm."""
    known = [r for r in runs if r.truth]

    def value(name: str) -> float:
        caught = sum(r.thresholds[name][0] is not None for r in known) / len(known)
        noisy = sum(r.thresholds[name][1] > 0 for r in runs) / len(runs)
        return caught - noisy

    return max(runs[0].thresholds, key=value)


def _diagnosis(runs: list[Run]) -> Json:
    seconds = [r.detect_seconds for r in runs if r.detect_seconds is not None]
    repair = [r.resolve_seconds for r in runs if r.fixed and r.resolve_seconds is not None]
    looks = [r.first_look_seconds for r in runs if r.first_look_seconds is not None]
    detected = [r for r in runs if r.detected]
    return {
        "detected": rate(r.detected for r in runs),
        "top1": rate(exact(r, 1) for r in runs),
        "top3": rate(exact(r, 3) for r in runs),
        "component_top1": rate(placed(r, 1) for r in runs),
        "component_top3": rate(placed(r, 3) for r in runs),
        "top1_if_detected": rate(exact(r, 1) for r in detected),
        "detect_median_s": percentile(seconds, 0.5),
        "detect_p90_s": percentile(seconds, 0.9),
        "fixed": rate(r.fixed for r in runs),
        "fixed_unattended": rate(r.fixed and not any(a[2] for a in r.actions) for r in runs),
        "first_fix_right": rate(r.first_fix_cleared for r in runs),
        "asked_approval": rate(r.asked_approval for r in runs),
        "handed_over": rate(r.escalated for r in runs),
        "false_recovery_claims": rate(r.false_recovery_claim for r in runs),
        "resolve_median_s": percentile(repair, 0.5),
        "useless_unattended": rate(useless(r, unattended=True) for r in runs),
        "useless_any": rate(useless(r) for r in runs),
        "first_look_median_s": percentile(looks, 0.5),
        "first_look_p90_s": percentile(looks, 0.9),
    }


def _false_alarms(runs: list[Run], harmless: list[Run]) -> Json:
    alarms = sum(r.false_alarms for r in runs)
    days = sum(r.ticks_without_fault for r in runs) * TICK_SECONDS / 86_400
    return {
        "per_day": round(alarms / days, 2) if days else None,
        "count": alarms,
        "days_observed": round(days, 2),
        "harmless_runs_with_alarm": rate(r.false_alarms > 0 for r in harmless),
    }


def _by(runs: list[Run], key: Callable[[Run], str]) -> dict[str, list[Run]]:
    groups: dict[str, list[Run]] = {}
    for run in runs:
        groups.setdefault(key(run), []).append(run)
    return groups


def _per_kind(runs: list[Run]) -> Json:
    table: Json = {}
    for kind, rows in _by(runs, lambda r: r.truth[0][1]).items():
        wrong = [r for r in rows if r.detected and not exact(r, 1) and r.ranking]
        mistaken = _by(wrong, lambda r: r.ranking[0][1])
        table[kind] = {
            "n": len(rows),
            "detected": sum(r.detected for r in rows),
            "top1": sum(exact(r, 1) for r in rows),
            "top3": sum(exact(r, 3) for r in rows),
            "component_top1": sum(placed(r, 1) for r in rows),
            "fixed": sum(r.fixed for r in rows),
            "detect_median_s": percentile(
                [r.detect_seconds for r in rows if r.detect_seconds is not None], 0.5
            ),
            "mistaken_for": {k: len(v) for k, v in mistaken.items()},
        }
    return table


def _calibration(runs: list[Run]) -> list[Json]:
    """When the responder says 80 %, is it right 80 % of the time?"""
    edges = (0.0, 0.4, 0.6, 0.8, 0.95, 1.01)
    table = []
    for low, high in zip(edges, edges[1:], strict=False):
        rows = [r for r in runs if r.ranking and low <= r.ranking[0][2] < high]
        if rows:
            share = rate(right(r) for r in rows)
            table.append(
                {
                    "low": share["low"],
                    "high": share["high"],
                    "from": low,
                    "to": min(high, 1.0),
                    "n": len(rows),
                    "said": round(sum(r.ranking[0][2] for r in rows) / len(rows), 3),
                    "right": round(share["value"], 3),
                }
            )
    return table


def _confidence(runs: list[Run]) -> Json:
    """Two summaries of how far stated confidence is from the truth. Lower is better."""
    rows = [(r.ranking[0][2], right(r)) for r in runs if r.ranking]
    if not rows:
        return {"n": 0, "brier": None, "calibration_error": None}
    bins: dict[int, list[tuple[float, bool]]] = {}
    for said, was_right in rows:
        bins.setdefault(min(9, int(said * 10)), []).append((said, was_right))
    gap = sum(abs(sum(s for s, _ in b) - sum(w for _, w in b)) for b in bins.values())
    return {
        "n": len(rows),
        "brier": round(sum((s - w) ** 2 for s, w in rows) / len(rows), 4),
        "calibration_error": round(gap / len(rows), 4),
    }
