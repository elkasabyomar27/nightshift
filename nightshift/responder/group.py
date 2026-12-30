"""Turns a pile of alerts into incidents: alerts that are close in time and in the graph."""

from __future__ import annotations

from collections.abc import Sequence

from nightshift.contracts import EDGES
from nightshift.responder.model import Alert

MAX_GAP_TICKS = 30

_NEIGHBOURS: dict[str, set[str]] = {}
for _a, _b in EDGES:
    _NEIGHBOURS.setdefault(_a, set()).add(_b)
    _NEIGHBOURS.setdefault(_b, set()).add(_a)


def related(a: Alert, b: Alert) -> bool:
    """Same or directly connected service, and started at about the same time."""
    near = a.service == b.service or b.service in _NEIGHBOURS[a.service]
    return near and abs(a.since - b.since) <= MAX_GAP_TICKS


def group_alerts(alerts: Sequence[Alert]) -> list[list[Alert]]:
    """Connected groups of related alerts, most severe group first."""
    left, groups = list(alerts), []
    while left:
        group, frontier = [], [left.pop(0)]
        while frontier:
            current = frontier.pop()
            group.append(current)
            joined = [other for other in left if related(current, other)]
            left = [other for other in left if other not in joined]
            frontier.extend(joined)
        groups.append(group)
    return sorted(groups, key=lambda g: -sum(min(a.score, 50) for a in g if a.symptom))
