"""The only route from a decision to the shop.

``SafeActuator`` wraps the real actuator and enforces every rule itself, so a mistake in the
user interface, the ranking or an AI model cannot skip a check. It takes a hypothesis and an
action from the runbook, never free text.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field

from nightshift.contracts import ActionResult, Actuator
from nightshift.responder.model import Diagnosis, Hypothesis
from nightshift.responder.runbook import ACTIONS, CAUSES, UNKNOWN

MIN_CONFIDENCE = 0.60
MAX_ATTEMPTS = 3
COOLDOWN_TICKS = 3
STATEFUL = frozenset({"database"})
HARMLESS_ON_STATEFUL = frozenset({"kill_slow_query", "renew_certificate"})


@dataclass(frozen=True, slots=True)
class Verdict:
    """Whether an action may run now, and why not if it may not."""

    allowed: bool
    needs_approval: bool
    reasons: tuple[str, ...]


@dataclass
class SafeActuator:
    actuator: Actuator
    _tokens: dict[str, tuple[str, str]] = field(default_factory=dict)
    _ran: list[tuple[str, int]] = field(default_factory=list)  # incident, tick

    def review(self, incident: str, tick: int, hypothesis: Hypothesis, diagnosis: Diagnosis) -> Verdict:
        """Judge the runbook action for a hypothesis. Does not run anything."""
        if hypothesis.cause == UNKNOWN or hypothesis.cause not in CAUSES:
            return Verdict(False, False, ("The cause is not in the runbook",))
        cause = CAUSES[hypothesis.cause]
        if hypothesis.component not in cause.where:
            return Verdict(False, False, (f"{cause.title} cannot occur there",))
        done = [t for i, t in self._ran if i == incident]
        if len(done) >= MAX_ATTEMPTS:
            return Verdict(False, False, (f"Already tried {MAX_ATTEMPTS} fixes",))
        if done and tick - done[-1] < COOLDOWN_TICKS:
            return Verdict(False, False, ("The last change has not settled yet",))

        action = ACTIONS[cause.action]
        reasons: list[str] = []
        if action.risk == "high":
            reasons.append(f"Risky action: {action.why.lower()}")
        if hypothesis.component in STATEFUL and action.name not in HARMLESS_ON_STATEFUL:
            reasons.append("It changes the database, which holds the only copy of the data")
        if hypothesis.confidence < MIN_CONFIDENCE:
            reasons.append(
                f"Confidence is {hypothesis.confidence:.0%}, below the {MIN_CONFIDENCE:.0%} "
                "needed to act alone"
            )
        if not backed_beyond_logs(hypothesis, diagnosis):
            reasons.append("Only log text points to this cause, and logs can be forged")
        return Verdict(True, bool(reasons), tuple(reasons))

    def approve(self, hypothesis: Hypothesis) -> str:
        """Called for a human decision. The token is good for one action on one target."""
        token = secrets.token_hex(8)
        self._tokens[token] = (CAUSES[hypothesis.cause].action, hypothesis.component)
        return token

    def run(
        self,
        incident: str,
        tick: int,
        hypothesis: Hypothesis,
        diagnosis: Diagnosis,
        token: str | None = None,
    ) -> ActionResult:
        """Run the runbook action, checking every rule again at the moment of use."""
        verdict = self.review(incident, tick, hypothesis, diagnosis)
        if not verdict.allowed:
            return ActionResult("rejected", verdict.reasons[0])
        action, target = CAUSES[hypothesis.cause].action, hypothesis.component
        if verdict.needs_approval and self._tokens.pop(token or "", None) != (action, target):
            return ActionResult("rejected", "This action needs a person's approval")
        self._ran.append((incident, tick))
        return self.actuator.execute(action, target)


def backed_beyond_logs(hypothesis: Hypothesis, diagnosis: Diagnosis) -> bool:
    """True if metrics, traces or changes also support the hypothesis."""
    sources = {e.id: e.source for e in diagnosis.evidence}
    support = sum(
        c.weight
        for c in hypothesis.contributions
        if c.weight > 0 and sources.get(c.evidence_id) in ("metric", "trace", "change")
    )
    return support >= 1.0
