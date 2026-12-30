"""Simple competitors. They see the same telemetry, at the same moment, as Nightshift."""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field

from nightshift.contracts import DEPENDENCIES, SERVICES, Observation
from nightshift.responder.model import Alert

QUIET_TICKS = 30  # alarms closer together than this count as one


@dataclass(frozen=True, slots=True)
class Thresholds:
    """Classic static alerting: fixed limits, the same at noon and at night."""

    error: float
    slow_factor: float  # p95 limit as a multiple of each service's usual p95
    cpu: float
    in_a_row: int

    @property
    def name(self) -> str:
        return f"error>{self.error:.0%} p95>{self.slow_factor:g}x cpu>{self.cpu:.0%} x{self.in_a_row}"


GRID: tuple[Thresholds, ...] = tuple(
    Thresholds(*row)
    for row in itertools.product((0.02, 0.05, 0.10), (1.5, 2.0, 3.0, 5.0), (0.7, 0.8, 0.9), (1, 3))
)

#: p95 of each service on an ordinary afternoon, in ms. What an engineer would read off a graph.
USUAL_P95: dict[str, float] = {
    "gateway": 74, "auth": 19, "catalog": 33, "cart": 22,
    "orders": 330, "payments": 300, "database": 9.7, "cache": 1.5,
}  # fmt: skip


@dataclass
class ThresholdWatcher:
    """Replays every threshold setting over one run."""

    grid: Sequence[Thresholds] = GRID
    _worst: list[tuple[float, float, float]] = field(default_factory=list)

    def observe(self, observation: Observation) -> None:
        rows = [observation.metrics.get(s, {}) for s in SERVICES]
        self._worst.append(
            (
                max(m.get("error_rate", 0.0) for m in rows),
                max(m.get("latency_p95", 0.0) / USUAL_P95[s]
                    for s, m in zip(SERVICES, rows, strict=True)),
                max(m.get("cpu", 0.0) for m in rows),
            )
        )  # fmt: skip

    def outcome(self, limits: Thresholds, onset: int, has_fault: bool) -> tuple[int | None, int]:
        """(ticks from onset to alarm or None, number of false alarms)."""
        streak, last_alarm, false_alarms = 0, -10_000, 0
        for tick, (error, slow, cpu) in enumerate(self._worst):
            over = error > limits.error or slow > limits.slow_factor or cpu > limits.cpu
            streak = streak + 1 if over else 0
            if streak < limits.in_a_row:
                continue
            if has_fault and tick >= onset:
                return tick - onset + 1, false_alarms
            if tick - last_alarm > QUIET_TICKS:
                false_alarms += 1
            last_alarm = tick
        return None, false_alarms


# --- who is to blame ----------------------------------------------------------------------


def loudest_service(alerts: Sequence[Alert]) -> list[str]:
    """Blame the service whose metrics moved furthest from normal."""
    volume: dict[str, float] = {}
    for alert in alerts:
        volume[alert.service] = max(volume.get(alert.service, 0.0), alert.score)
    return sorted(volume, key=lambda s: -volume[s])


def first_to_alert(alerts: Sequence[Alert]) -> list[str]:
    """Blame whoever alerted first; the loudest wins a tie."""
    loud = loudest_service(alerts)
    since = {s: min(a.since for a in alerts if a.service == s) for s in loud}
    return sorted(loud, key=lambda s: (since[s], loud.index(s)))


def deepest_alerting(alerts: Sequence[Alert]) -> list[str]:
    """Follow the dependency graph down: blame alerting services whose dependencies are fine."""
    loud = loudest_service(alerts)
    unwell = {a.service for a in alerts if a.symptom}
    leaf = [s for s in loud if s in unwell and not unwell & set(DEPENDENCIES[s])]
    return leaf + [s for s in loud if s not in leaf]


BLAMERS = {
    "loudest service": loudest_service,
    "first to alert": first_to_alert,
    "deepest alerting service": deepest_alerting,
}
