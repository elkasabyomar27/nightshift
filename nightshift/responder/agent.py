"""The responder's main loop: one observation in, at most one action out.

watching -> gathering -> (awaiting approval) -> verifying -> resolved
                 ^                                  |
                 +------- cause ruled out ----------+--> escalated after three attempts
"""

from __future__ import annotations

from dataclasses import dataclass, field

from nightshift.contracts import TICK_SECONDS, Actuator, Observation
from nightshift.responder.detect import Baseline, Detector
from nightshift.responder.evidence import CaseEvidence, collect
from nightshift.responder.group import group_alerts
from nightshift.responder.history import History
from nightshift.responder.model import Alert, Attempt, Diagnosis, Hypothesis, Incident, Phase, Step
from nightshift.responder.rank import Ranker, Signatures
from nightshift.responder.runbook import CAUSES, UNKNOWN, describe, title
from nightshift.responder.safety import (
    MAX_ATTEMPTS,
    MIN_CONFIDENCE,
    SafeActuator,
    Verdict,
    best_repair,
    repair_confidence,
    second_fault,
    telling_clues,
)

GATHER_TICKS = 4
LOOK_LONGER_TICKS = 12  # when unsure, keep watching until this long after detection
SETTLE_TICKS = 3
CALM_TICKS = 5
HELPED = 0.5  # symptoms on the target must shrink to this share for a fix to count as helpful
RECOVERY_LIMIT = 20
LOOKBACK = 30


@dataclass
class Responder:
    actuator: Actuator
    ranker: Ranker = field(default_factory=lambda: Ranker(Signatures.load()))
    history: History = field(default_factory=History)
    incidents: list[Incident] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)
    baseline: Baseline | None = None
    pending: Verdict | None = None
    last_case: CaseEvidence | None = None

    def __post_init__(self) -> None:
        self.safety = SafeActuator(self.actuator)
        self._detector = Detector()
        self._phase_since = 0
        self._calm = 0
        self._onset = 0
        self._approved: str | None = None
        self._declined = False
        self._waiting = False
        self._unwell: dict[str, float] = {}  # symptoms when the last fix ran
        self._clues: frozenset[str] = frozenset()  # what pointed to the cause it was for
        self.proposal: Hypothesis | None = None  # the cause whose repair is proposed

    @property
    def current(self) -> Incident | None:
        last = self.incidents[-1] if self.incidents else None
        return last if last and last.closed is None else None

    # --- the loop -----------------------------------------------------------------------

    def observe(self, observation: Observation) -> None:
        self.history.add(observation, trusted=self.current is None and not self._suspicious())
        self.alerts, self.baseline = self._detector.update(self.history)
        incident = self.current
        if incident is None:
            self._maybe_open()
            return
        for alert in self.alerts:
            incident.alerts.setdefault(alert.key, alert)
        handler = {
            Phase.GATHERING: self._gather,
            Phase.AWAITING_APPROVAL: self._await_approval,
            Phase.VERIFYING: self._verify,
            Phase.ESCALATED: self._wait_for_calm,
        }.get(incident.phase)
        if handler:
            handler(incident)

    def _suspicious(self) -> bool:
        return any(a.symptom for a in self.alerts)

    def _maybe_open(self) -> None:
        groups = group_alerts(self.alerts)
        if not groups or not any(a.symptom for a in groups[0]):
            return
        alerts = groups[0]
        first = min(a.since for a in alerts)
        self._onset = max(first, self.history.tick - LOOKBACK)
        self.history.distrust(self._onset - 1)
        incident = Incident(f"INC-{len(self.incidents) + 1:03d}", self.history.tick)
        incident.alerts = {a.key: a for a in alerts}
        self._waiting = False
        self.incidents.append(incident)
        names = ", ".join(incident.services)
        self._enter(
            incident,
            Phase.GATHERING,
            "Noticed a problem",
            f"{len(alerts)} related alert(s) on {names}, grouped into one incident",
        )

    def _gather(self, incident: Incident) -> None:
        if not self._suspicious():
            self._calm += 1
            if self._calm >= CALM_TICKS:
                self._close(
                    incident,
                    Phase.RESOLVED,
                    "self-resolved",
                    "It cleared by itself",
                    "Symptoms went away before any action was taken",
                )
            return
        self._calm = 0
        waited = self.history.tick - self._phase_since
        if waited < GATHER_TICKS or waited % GATHER_TICKS:
            return
        diagnosis = self._look(incident)
        best = best_repair(diagnosis)
        sure = best is not None and repair_confidence(best, diagnosis) >= MIN_CONFIDENCE
        if not sure and waited < LOOK_LONGER_TICKS:
            if not self._waiting:
                self._step(incident, "Not sure yet", "Several causes fit. Watching a little longer")
            self._waiting = True
            return
        self._decide(incident, diagnosis)

    def _look(self, incident: Incident) -> Diagnosis:
        """Rank the causes on what has been seen so far. Decides nothing."""
        assert self.baseline is not None
        tried = {a.hypothesis.key for a in incident.attempts}
        first = self._onset - 1
        if incident.attempts:
            first = incident.attempts[-1].tick + SETTLE_TICKS
        first = max(0, first, self.history.tick - LOOKBACK)
        self.last_case = collect(self.history, self.baseline, self._onset, first)
        return self.ranker.rank(self.last_case, self.history.tick, tried)

    def _decide(self, incident: Incident, diagnosis: Diagnosis) -> None:
        """Act, ask a person, or hand over."""
        incident.diagnoses.append(diagnosis)
        self._explain(incident, diagnosis)
        best, top = best_repair(diagnosis), diagnosis.top
        self.proposal = best
        if best is None or top is None:
            self._close_to_human(incident, "The evidence fits no cause in the runbook.")
            return
        verdict = self.safety.review(incident.id, self.history.tick, best, diagnosis)
        action = describe(CAUSES[best.cause].action, best.component)
        if top.cause == UNKNOWN and not verdict.allowed:
            where = f"The evidence fits no cause in the runbook. It is most likely in {top.component}."
            self._close_to_human(incident, where)
            return
        if not verdict.allowed:
            self._close_to_human(incident, verdict.reasons[0])
        elif verdict.needs_approval:
            self.pending, self._approved, self._declined = verdict, None, False
            self._enter(
                incident,
                Phase.AWAITING_APPROVAL,
                f"Asked for approval: {action}",
                ". ".join(verdict.reasons),
            )
        else:
            self._act(incident, None)

    def _explain(self, incident: Incident, diagnosis: Diagnosis) -> None:
        if diagnosis.quarantined:
            self._step(
                incident,
                "Set aside suspicious log lines",
                f"{len(diagnosis.quarantined)} line(s) read like instructions. "
                "They were not used as evidence and changed nothing",
                diagnosis.quarantined,
            )
        top = diagnosis.top
        if not top:
            return
        reasons = [c for c in top.contributions if c.weight > 0 and c.evidence_id]
        runners = ", ".join(
            f"{title(h.cause).lower()} on {h.component} ({h.confidence:.0%})"
            for h in diagnosis.hypotheses[1:3]
        )
        self._step(
            incident,
            f"Most likely cause: {title(top.cause).lower()} on {top.component}",
            f"Confidence {top.confidence:.0%}. Also considered: {runners}",
            tuple(c.evidence_id for c in reasons),
        )
        other = second_fault(top, diagnosis) if top.cause in CAUSES else None
        if other:
            self._step(
                incident,
                "This looks like two separate faults",
                f"{title(top.cause)} on {top.component} and {title(other.cause).lower()} on "
                f"{other.component} each have their own telling clue. One at a time",
            )
        elif rival := diagnosis.rival:
            self._step(incident, *_cannot_tell(top, rival))

    # --- approval -----------------------------------------------------------------------

    def approve(self) -> bool:
        """A person says yes to the pending action."""
        incident = self.current
        if not incident or incident.phase is not Phase.AWAITING_APPROVAL:
            return False
        assert self.proposal is not None
        self._approved = self.safety.approve(self.proposal)
        return True

    def decline(self) -> bool:
        incident = self.current
        if not incident or incident.phase is not Phase.AWAITING_APPROVAL:
            return False
        self._declined = True
        return True

    def _await_approval(self, incident: Incident) -> None:
        if self._declined:
            self._step(incident, "Fix declined", "A person said no", author_human=True)
            self._close_to_human(incident, "The proposed fix was declined")
        elif self._approved:
            token, self._approved = self._approved, None
            self._step(incident, "Fix approved", "A person said yes", author_human=True)
            self._act(incident, token)

    # --- acting and checking ------------------------------------------------------------

    def _act(self, incident: Incident, token: str | None) -> None:
        diagnosis = incident.diagnoses[-1]
        top = self.proposal
        assert top is not None
        self.pending = None
        self._unwell = {a.service: a.score for a in self.alerts if a.symptom}
        self._clues = telling_clues(top, diagnosis)
        cause = CAUSES[top.cause]
        tick = self.history.tick
        attempt = Attempt(tick, top, cause.action, top.component, token is not None)
        result = self.safety.run(incident.id, tick, top, diagnosis, token)
        incident.attempts.append(attempt)
        if result.status == "rejected":
            attempt.outcome = "rejected"
            self._close_to_human(incident, result.message)
            return
        how = "after approval" if token else "alone, because the action is low risk"
        self._enter(
            incident,
            Phase.VERIFYING,
            f"{describe(cause.action, top.component)}",
            f"Ran {how}. Now watching for recovery",
        )

    def _verify(self, incident: Incident) -> None:
        waited = self.history.tick - self._phase_since
        if waited <= SETTLE_TICKS:
            return
        self._calm = 0 if self._suspicious() else self._calm + 1
        attempt = incident.attempts[-1]
        if self._calm >= CALM_TICKS:
            attempt.outcome = "recovered"
            minutes = (self.history.tick - self._onset) * TICK_SECONDS / 60
            self._close(
                incident,
                Phase.RESOLVED,
                "fixed",
                "Recovery confirmed",
                f"Every metric has been normal for {CALM_TICKS * TICK_SECONDS} seconds. "
                f"The incident lasted {minutes:.0f} minutes",
            )
        elif waited >= RECOVERY_LIMIT:
            attempt.outcome = "no recovery"
            left = ", ".join(dict.fromkeys(a.service for a in self.alerts if a.symptom))
            self._step(
                incident,
                "The shop has not fully recovered",
                f"Still unwell: {left or 'unstable'}. Either the cause was wrong or there is a "
                "second one. Ruling this one out and looking again",
            )
            look = self._look(incident)
            self.safety.record_outcome(incident.id, self._helped(attempt.target))
            if len(incident.attempts) >= MAX_ATTEMPTS:
                self._close_to_human(incident, f"{MAX_ATTEMPTS} fixes did not bring recovery")
            else:
                incident.phase = Phase.GATHERING
                self._decide(incident, look)

    def _helped(self, target: str) -> bool:
        """Whether the last fix changed anything where it was aimed.

        With two faults the shop stays unwell after a right fix. So look at the target: its
        telling clue is gone, or it has calmed down.
        """
        assert self.last_case is not None
        now = self.last_case.levels.get(target, {})
        if self._clues and not any(now.get(clue, 0) for clue in self._clues):
            return True
        before = self._unwell.get(target, 0.0)
        after = max((a.score for a in self.alerts if a.symptom and a.service == target), default=0.0)
        return after < HELPED * before

    def _wait_for_calm(self, incident: Incident) -> None:
        self._calm = 0 if self._suspicious() else self._calm + 1
        if self._calm >= CALM_TICKS:
            incident.closed = self.history.tick
            self._step(incident, "The shop is healthy again", "Closed after the handover")

    # --- bookkeeping --------------------------------------------------------------------

    def _close_to_human(self, incident: Incident, reason: str) -> None:
        self.pending = None
        incident.outcome = "handed over"
        self._enter(incident, Phase.ESCALATED, "Handed over to a person", reason)

    def _close(self, incident: Incident, phase: Phase, outcome: str, heading: str, detail: str) -> None:
        incident.outcome = outcome
        self._enter(incident, phase, heading, detail)
        incident.closed = self.history.tick

    def _enter(self, incident: Incident, phase: Phase, heading: str, detail: str) -> None:
        incident.phase = phase
        self._phase_since = self.history.tick
        self._calm = 0
        self._step(incident, heading, detail)

    def _step(
        self,
        incident: Incident,
        heading: str,
        detail: str,
        refs: tuple[str, ...] = (),
        author_human: bool = False,
    ) -> None:
        author = "human" if author_human else "built-in rules"
        step = Step(self.history.tick, incident.phase, heading, detail, author, refs)  # type: ignore[arg-type]
        incident.steps.append(step)


def _cannot_tell(top: Hypothesis, rival: Hypothesis) -> tuple[str, str]:
    """Say plainly that two causes look alike, and whether that matters for the repair."""

    def name(h: Hypothesis) -> str:
        return f"{title(h.cause).lower()} on {h.component}"

    known = top.cause != UNKNOWN and rival.cause != UNKNOWN
    same = known and (CAUSES[top.cause].action, top.component) == (
        CAUSES[rival.cause].action, rival.component,
    )  # fmt: skip
    detail = f"{top.confidence:.0%} against {rival.confidence:.0%}. "
    detail += "Both have the same repair" if same else "They need different repairs"
    if not known:
        detail = f"{top.confidence:.0%} against {rival.confidence:.0%}. It may be something new"
    return f"Cannot tell {name(top)} from {name(rival)}", detail
