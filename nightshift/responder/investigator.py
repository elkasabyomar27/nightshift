"""One interface for "look at the case and explain it", with a built-in implementation.

An investigator receives a ``CaseFile``: a copy of the facts, with no reference to the
actuator, the safety gate or the live responder. Whatever it returns is shown to people and
labelled with its author. It cannot start, stop or change an action.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Protocol

from nightshift.contracts import SERVICES, TICK_SECONDS, ChangeEvent, Clock, LogLine, Span
from nightshift.responder.agent import Responder
from nightshift.responder.history import METRICS
from nightshift.responder.model import Author, Diagnosis, Incident
from nightshift.responder.runbook import CAUSES, UNKNOWN, describe, title

SERIES_TICKS = 60


@dataclass(frozen=True)
class CaseFile:
    """Read-only copy of everything known about one incident."""

    incident: Incident
    clock: Clock
    now: int
    metrics: dict[str, dict[str, list[float]]]  # service -> metric -> recent values
    usual: dict[str, dict[str, float]]
    logs: tuple[LogLine, ...]
    spans: tuple[Span, ...]
    changes: tuple[ChangeEvent, ...]

    @property
    def diagnosis(self) -> Diagnosis | None:
        return self.incident.diagnoses[0] if self.incident.diagnoses else None


def open_case(responder: Responder, incident: Incident, clock: Clock) -> CaseFile:
    history = responder.history
    first = max(0, incident.opened - SERIES_TICKS // 2)
    baseline = responder.baseline
    window = history.recent(SERIES_TICKS)
    return CaseFile(
        incident=copy.deepcopy(incident),
        clock=copy.copy(clock),
        now=history.tick,
        metrics={
            s: {m: [float(v) for v in window[i, j]] for j, m in enumerate(METRICS)}
            for i, s in enumerate(SERVICES)
        },
        usual={
            s: {m: float(baseline.median[i, j]) for j, m in enumerate(METRICS)}
            for i, s in enumerate(SERVICES)
        }
        if baseline
        else {},
        logs=tuple(history.logs_between(first, history.tick)),
        spans=tuple(history.spans_between(first, history.tick)),
        changes=tuple(history.changes_between(first, history.tick)),
    )


@dataclass(frozen=True, slots=True)
class Opinion:
    author: Author
    component: str
    cause: str
    reasoning: str
    evidence_ids: tuple[str, ...] = ()
    looked_at: tuple[str, ...] = ()  # read-only tool calls, for the audit trail
    note: str = ""


@dataclass(frozen=True, slots=True)
class Report:
    author: Author
    markdown: str
    note: str = ""


class Investigator(Protocol):
    def investigate(self, case: CaseFile) -> Opinion: ...

    def write_report(self, case: CaseFile) -> Report: ...


class BuiltInInvestigator:
    """Explains the ranker's own conclusion and fills in a report template."""

    def investigate(self, case: CaseFile) -> Opinion:
        top = case.diagnosis.top if case.diagnosis else None
        if top is None:
            return Opinion("built-in rules", "", UNKNOWN, "No diagnosis was made.")
        reasons = [c for c in top.contributions if c.weight > 0 and c.evidence_id][:4]
        text = ". ".join(c.text for c in reasons) or "No single strong clue"
        return Opinion(
            "built-in rules", top.component, top.cause, text, tuple(c.evidence_id for c in reasons)
        )

    def write_report(self, case: CaseFile) -> Report:
        return Report("built-in rules", _template(case))


def _template(case: CaseFile) -> str:
    incident, clock = case.incident, case.clock
    top = case.diagnosis.top if case.diagnosis else None
    fixed = next((a for a in incident.attempts if a.outcome == "recovered"), None)
    final = fixed.hypothesis if fixed else top
    end = incident.closed if incident.closed is not None else case.now
    minutes = (end - incident.opened) * TICK_SECONDS / 60
    where = f"{title(final.cause)} on {final.component}" if final else "Unexplained problem"

    lines = [f"# {incident.id}: {where}", "", "## Summary", ""]
    lines.append(
        f"Opened at {clock.label(incident.opened)}, lasted {minutes:.0f} minutes after detection. "
        f"Outcome: {incident.outcome or 'still open'}. "
        f"Services with symptoms: {', '.join(incident.services)}."
    )
    lines += ["", "## Impact", "", _impact(case)]
    lines += ["", "## Cause and evidence", ""]
    for number, diagnosis in enumerate(incident.diagnoses, 1):
        best = diagnosis.top
        if not best:
            continue
        prefix = f"Look {number}: " if len(incident.diagnoses) > 1 else ""
        lines.append(
            f"{prefix}**{title(best.cause)} on {best.component}**, confidence {best.confidence:.0%}."
        )
        found = {e.id: e for e in diagnosis.evidence}
        for reason in [c for c in best.contributions if c.weight > 0 and c.evidence_id][:5]:
            refs = found[reason.evidence_id].refs if reason.evidence_id in found else ()
            tail = f" [{', '.join(refs)}]" if refs else ""
            lines.append(f"- {reason.text}{tail}")
        lines.append("")
    lines += ["## What was done", ""]
    if not incident.attempts:
        lines.append("No action was taken automatically.")
    for attempt in incident.attempts:
        who = "approved by a person" if attempt.approved_by_human else "ran unattended"
        lines.append(
            f"- {clock.label(attempt.tick)} {describe(attempt.action, attempt.target)} "
            f"({who}): {attempt.outcome}"
        )
    lines += ["", "## Timeline", ""]
    lines += [f"- {clock.label(s.tick)} {s.title}" for s in incident.steps]
    lines += ["", "## Follow-up", ""]
    acted = dict.fromkeys(a.hypothesis.cause for a in incident.attempts)
    follow = [CAUSES[c].follow_up for c in acted if c in CAUSES]
    lines += [f"- {text}" for text in follow] or ["- Find the cause by hand and extend the runbook."]
    return "\n".join(lines)


def _impact(case: CaseFile) -> str:
    front = case.metrics["gateway"]
    errors = [v for v in front["error_rate"] if v == v]
    slow = [v for v in front["latency_p50"] if v == v]
    usual = case.usual.get("gateway", {}).get("latency_p50", 0.0)
    if not errors or not slow:
        return "Not measured."
    return (
        f"At worst {max(errors):.1%} of customer requests failed and the median page took "
        f"{max(slow):.0f} ms (normally {usual:.0f} ms)."
    )
