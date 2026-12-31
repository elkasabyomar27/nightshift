"""Plain data the responder passes between its stages."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

Source = Literal["metric", "log", "trace", "change", "graph"]
Author = Literal["built-in rules", "AI model", "human"]


CLOSE = 1 / 3  # a runner-up with this share of the leader's confidence cannot be ruled out


class Phase(StrEnum):
    WATCHING = "watching"
    GATHERING = "gathering"
    AWAITING_APPROVAL = "awaiting approval"
    VERIFYING = "verifying"
    RESOLVED = "resolved"
    ESCALATED = "escalated"


@dataclass(frozen=True, slots=True)
class Alert:
    """One metric on one service that has been abnormal for several samples in a row."""

    service: str
    metric: str
    since: int
    value: float
    baseline: float
    score: float  # robust z-score
    symptom: bool  # symptoms open incidents; the rest is only context

    @property
    def key(self) -> tuple[str, str]:
        return self.service, self.metric


@dataclass(frozen=True, slots=True)
class Evidence:
    """One observed fact. ``refs`` are log, trace or change ids that anyone can look up."""

    id: str
    source: Source
    component: str
    feature: str
    level: int
    text: str
    refs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Contribution:
    """How far one piece of evidence moved one hypothesis, in log-odds."""

    evidence_id: str
    text: str
    weight: float


@dataclass(frozen=True, slots=True)
class Hypothesis:
    component: str
    cause: str  # a runbook key, or "unknown"
    score: float
    confidence: float
    contributions: tuple[Contribution, ...] = ()

    @property
    def key(self) -> tuple[str, str]:
        return self.component, self.cause


@dataclass(frozen=True, slots=True)
class Diagnosis:
    tick: int
    hypotheses: tuple[Hypothesis, ...]
    evidence: tuple[Evidence, ...]
    quarantined: tuple[str, ...] = ()  # log ids that looked like instructions

    @property
    def top(self) -> Hypothesis | None:
        return self.hypotheses[0] if self.hypotheses else None

    @property
    def rival(self) -> Hypothesis | None:
        """The second-best cause, if it is too close to the first to rule out."""
        if len(self.hypotheses) < 2:
            return None
        first, second = self.hypotheses[:2]
        close = second.confidence >= CLOSE * first.confidence and second.confidence >= 0.15
        return second if close else None


@dataclass(frozen=True, slots=True)
class Step:
    """One line of the investigation, as shown to people."""

    tick: int
    phase: Phase
    title: str
    detail: str
    author: Author = "built-in rules"
    evidence_ids: tuple[str, ...] = ()


@dataclass(slots=True)
class Attempt:
    tick: int
    hypothesis: Hypothesis
    action: str
    target: str
    approved_by_human: bool
    outcome: Literal["running", "recovered", "no recovery", "rejected"] = "running"


@dataclass(slots=True)
class Incident:
    id: str
    opened: int
    phase: Phase = Phase.GATHERING
    alerts: dict[tuple[str, str], Alert] = field(default_factory=dict)
    diagnoses: list[Diagnosis] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    closed: int | None = None
    outcome: str = ""

    @property
    def services(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(a.service for a in self.alerts.values()))
