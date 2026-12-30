"""Everything the responder has observed so far, in a form that is quick to query."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypeVar

import numpy as np
from numpy.typing import NDArray

from nightshift.contracts import SERVICES, ChangeEvent, LogLine, Observation, Span

Array = NDArray[np.float64]
Item = TypeVar("Item", LogLine, Span, ChangeEvent)

METRICS: tuple[str, ...] = (
    "rps",
    "error_rate",
    "latency_p50",
    "latency_p95",
    "cpu",
    "memory",
    "disk",
    "workers_busy",
    "pool_used",
    "hit_ratio",
    "restarts",
)

BASELINE_TICKS = 60
BASELINE_LAG = 6


class History:
    def __init__(self) -> None:
        self.tick = -1
        self._values = np.full((len(SERVICES), len(METRICS), 512), np.nan)
        self._trusted = np.zeros(512, dtype=bool)
        self.logs: list[LogLine] = []
        self.spans: list[Span] = []
        self.changes: list[ChangeEvent] = []

    def add(self, observation: Observation, trusted: bool) -> None:
        """Store one tick. Untrusted ticks (during an incident) never become the baseline."""
        self.tick = observation.tick
        if self.tick >= self._values.shape[2]:
            self._grow()
        for i, service in enumerate(SERVICES):
            for metric, value in observation.metrics.get(service, {}).items():
                self._values[i, METRICS.index(metric), self.tick] = value
        self._trusted[self.tick] = trusted
        self.logs.extend(observation.logs)
        self.spans.extend(observation.spans)
        self.changes.extend(observation.changes)

    def _grow(self) -> None:
        size = self._values.shape[2]
        pad = np.full((len(SERVICES), len(METRICS), size), np.nan)
        self._values = np.concatenate([self._values, pad], axis=2)
        self._trusted = np.concatenate([self._trusted, np.zeros(size, dtype=bool)])

    def distrust(self, first: int) -> None:
        """Mark recent ticks as abnormal once we learn that an incident had begun."""
        self._trusted[max(0, first) : self.tick + 1] = False

    def recent(self, ticks: int) -> Array:
        """(service, metric, time) for the last ``ticks`` samples."""
        return self._values[:, :, max(0, self.tick - ticks + 1) : self.tick + 1]

    def series(self, service: str, metric: str, ticks: int) -> Array:
        values: Array = self.recent(ticks)[SERVICES.index(service), METRICS.index(metric)]
        return values

    def baseline_ticks(self) -> NDArray[np.int64]:
        usable = np.flatnonzero(self._trusted[: max(0, self.tick - BASELINE_LAG + 1)])
        return usable[-BASELINE_TICKS:]

    def baseline(self) -> Array:
        """(service, metric, time) for the ticks we consider normal."""
        return self._values[:, :, self.baseline_ticks()]

    def logs_between(self, first: int, last: int) -> list[LogLine]:
        return _window(self.logs, first, last)

    def spans_between(self, first: int, last: int) -> list[Span]:
        return _window(self.spans, first, last)

    def changes_between(self, first: int, last: int) -> list[ChangeEvent]:
        return _window(self.changes, first, last)


def _window(items: Iterable[Item], first: int, last: int) -> list[Item]:
    return [item for item in items if first <= item.tick <= last]
