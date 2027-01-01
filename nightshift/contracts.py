"""Everything the shop and the responder are allowed to share.

The responder sees the world only through these types. None of them carries the injected
fault, its name, or whether an action was the right one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

TICK_SECONDS = 10

SERVICES: tuple[str, ...] = (
    "gateway",
    "auth",
    "catalog",
    "cart",
    "orders",
    "payments",
    "database",
    "cache",
)

#: caller -> services it calls. This is the published dependency graph.
DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "gateway": ("auth", "catalog", "cart", "orders"),
    "auth": ("cache", "database"),
    "catalog": ("cache", "database"),
    "cart": ("cache", "database"),
    "orders": ("cart", "payments", "database"),
    "payments": ("database",),
    "database": (),
    "cache": (),
}

EDGES: tuple[tuple[str, str], ...] = tuple(
    (caller, callee) for caller, callees in DEPENDENCIES.items() for callee in callees
)

#: A third party that payments calls. We see calls to it but cannot see inside it.
EXTERNAL = "card-provider"

Level = Literal["INFO", "WARN", "ERROR"]
SpanStatus = Literal["ok", "error", "timeout", "unreachable"]
ChangeKind = Literal[
    # written in the change list by whoever made the change
    "deploy", "config", "key-rotation", "job", "scale",
    # read from the service itself: what it now runs, whether or not anybody wrote it down
    "running-release", "running-settings", "running-key",
]  # fmt: skip

#: How a listed change shows up when the service is asked what it runs.
RUNNING: dict[ChangeKind, ChangeKind] = {
    "deploy": "running-release",
    "config": "running-settings",
    "key-rotation": "running-key",
}
#: A reading may come this many ticks after the change.
READING_DELAY = 6


def link(caller: str, callee: str) -> str:
    """Name of the network link between two services."""
    return f"{caller}->{callee}"


@dataclass(frozen=True, slots=True)
class LogLine:
    id: str
    tick: int
    service: str
    level: Level
    message: str


@dataclass(frozen=True, slots=True)
class Span:
    """One call. ``client_ms`` is what the caller waited, ``server_ms`` what the callee spent."""

    trace_id: str
    span_id: int
    parent_id: int | None
    tick: int
    caller: str
    service: str
    client_ms: float
    server_ms: float
    status: SpanStatus


@dataclass(frozen=True, slots=True)
class ChangeEvent:
    id: str
    tick: int
    service: str
    kind: ChangeKind
    summary: str


@dataclass(frozen=True, slots=True)
class Observation:
    """What monitoring collected during one tick. Missing metrics were not scraped."""

    tick: int
    metrics: dict[str, dict[str, float]]
    logs: tuple[LogLine, ...] = ()
    spans: tuple[Span, ...] = ()
    changes: tuple[ChangeEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class ActionRequest:
    action: str
    target: str
    #: Issued by a human through the safety gate. Risky actions are refused without it.
    approval: str | None = None


@dataclass(frozen=True, slots=True)
class ActionResult:
    """Says whether the action ran. Never says whether it was the right one."""

    status: Literal["executed", "rejected"]
    message: str


class Actuator(Protocol):
    def execute(self, action: str, target: str) -> ActionResult: ...


@dataclass(slots=True)
class Clock:
    """Turns ticks into simulated wall-clock time."""

    start_hour: float = 9.0
    day_seconds: int = field(default=86_400, repr=False)

    def seconds(self, tick: int) -> float:
        return (self.start_hour * 3600 + tick * TICK_SECONDS) % self.day_seconds

    def label(self, tick: int) -> str:
        total = int(self.seconds(tick))
        return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"
