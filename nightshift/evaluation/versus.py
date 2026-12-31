"""Puts two responders side by side, on the same incidents, without hiding what got worse."""

from __future__ import annotations

from typing import Any

Json = dict[str, Any]

#: (section, key, label, whether more is better). Prices of caution are judged like the rest.
ROWS: tuple[tuple[str, str, str, bool], ...] = (
    ("novel", "useless_unattended", "Unknown fault: ran a useless fix without asking", False),
    ("novel", "useless_any", "Unknown fault: ran any useless fix, even an approved one", False),
    ("novel", "admitted_unknown", "Unknown fault: said at once that it did not know", True),
    ("novel", "right_component", "Unknown fault: named the right service", True),
    ("all_known", "detected", "Known faults: noticed", True),
    ("all_known", "top1", "Known faults: exact cause first", True),
    ("all_known", "top3", "Known faults: exact cause in the top three", True),
    ("all_known", "component_top1", "Known faults: right component first", True),
    ("all_known", "fixed", "Known faults: fixed", True),
    ("all_known", "fixed_unattended", "Known faults: fixed without asking anyone", True),
    ("all_known", "asked_approval", "Known faults: had to ask a person", False),
    ("all_known", "handed_over", "Known faults: handed over", False),
    ("all_known", "useless_any", "Known faults: ran a useless fix", False),
    ("all_known", "false_recovery_claims", "Known faults: said recovered when it was not", False),
    ("double", "fixed", "Two faults: both fixed", True),
    ("double", "fixed_unattended", "Two faults: both fixed without asking", True),
    ("double", "both_in_top3", "Two faults: both in the first top three", True),
    ("false_alarms", "harmless_runs_with_alarm", "Harmless events that raised an alarm", False),
)
PLAIN: tuple[tuple[str, str, str], ...] = (
    ("false_alarms", "per_day", "False alarms per day"),
    ("confidence", "calibration_error", "Known faults: gap between stated and real confidence"),
    ("confidence_all", "calibration_error", "All faults: gap between stated and real confidence"),
    ("confidence_all", "brier", "All faults: Brier score"),
    ("all_known", "detect_median_s", "Median seconds to notice"),
    ("all_known", "detect_p90_s", "Seconds to notice, nine in ten"),
    ("all_known", "first_look_median_s", "Median seconds to a first diagnosis"),
    ("all_known", "first_look_p90_s", "Seconds to a first diagnosis, nine in ten"),
    ("all_known", "resolve_median_s", "Median seconds to recovery, when fixed"),
)


def side_by_side(old: Json, new: Json) -> list[Json]:
    """One row per measure, with a verdict. "clear" means the 95 % intervals do not overlap."""
    rows = []
    for section, key, label, more_is_better in ROWS:
        a, b = old[section][key], new[section][key]
        if not a["n"] or not b["n"]:
            continue
        clear = a["high"] < b["low"] or b["high"] < a["low"]
        rows.append(_row(label, a["value"], b["value"], more_is_better, "share", clear, a, b))
    for section, key, label in PLAIN:
        a, b = old[section][key], new[section][key]
        if a is not None and b is not None:
            rows.append(_row(label, a, b, False, "number", None, None, None))
    for kind, row in new["per_kind"].items():
        was = old["per_kind"].get(kind)
        for key, name in (("top1", "cause first"), ("fixed", "fixed")):
            if was and row[key] < was[key]:
                label = f"{kind}: {name}, of {row['n']}"
                rows.append(_row(label, was[key], row[key], True, "count", None, None, None))
    return rows


def _row(
    label: str, old: float, new: float, more_is_better: bool, unit: str,
    clear: bool | None, old_rate: Json | None, new_rate: Json | None,
) -> Json:  # fmt: skip
    verdict = "same" if old == new else "better" if (new > old) == more_is_better else "worse"
    return {"label": label, "old": old, "new": new, "unit": unit, "verdict": verdict,
            "clear": clear, "old_rate": old_rate, "new_rate": new_rate}  # fmt: skip
