"""The only route from a decision to the shop.

``SafeActuator`` wraps the real actuator and enforces every rule itself, so a mistake in the
user interface, the ranking or an AI model cannot skip a check. It takes a hypothesis and an
action from the runbook, never free text.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field

from nightshift.contracts import EDGES, ActionResult, Actuator
from nightshift.responder.model import Diagnosis, Hypothesis
from nightshift.responder.runbook import ACTIONS, CAUSES, CHANGES, UNKNOWN, UNLISTED

MIN_CONFIDENCE = 0.80  # that this repair is right, to run it without asking
# Below these a proposal would be a guess, so hand over instead of asking.
MIN_TO_ASK = 0.40
MIN_TO_ASK_WITH_PROOF = 0.20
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
    _useless: set[str] = field(default_factory=set)  # incidents in which a fix changed nothing

    def record_outcome(self, incident: str, helped: bool) -> None:
        """After a fix that changed nothing, the reading was wrong. No more acting alone."""
        if not helped:
            self._useless.add(incident)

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

        sure = repair_confidence(hypothesis, diagnosis)
        clues = proofs(hypothesis, diagnosis)
        shown = bool(clues)
        if sure < (MIN_TO_ASK_WITH_PROOF if shown else MIN_TO_ASK):
            why = f"Only {sure:.0%} sure of the best repair, too little to propose it"
            return Verdict(False, False, (why,))

        top = diagnosis.top
        stranger = top is not None and top.key == (hypothesis.component, UNKNOWN)
        if stranger and shown and clues <= CHANGES:
            why = "Something changed there, but the trouble looks more like an unknown fault"
            return Verdict(False, False, (why,))

        action = ACTIONS[cause.action]
        reasons: list[str] = []
        if incident in self._useless:
            reasons.append("An earlier fix changed nothing, so the first reading was wrong")
        if action.risk == "high":
            reasons.append(f"Risky action: {action.why.lower()}")
        if hypothesis.component in STATEFUL and action.name not in HARMLESS_ON_STATEFUL:
            reasons.append("It changes the database, which holds the only copy of the data")
        if sure < MIN_CONFIDENCE:
            reasons.append(
                f"{sure:.0%} sure that this is the right repair, below the {MIN_CONFIDENCE:.0%} "
                "needed to act alone"
            )
        if not shown:
            reasons.append(f"Nothing seen so far is specific to this cause ({cause.title.lower()})")
        elif clues <= UNLISTED:
            reasons.append("The only telling clue is a change that is not in the change list")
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


def repair_confidence(hypothesis: Hypothesis, diagnosis: Diagnosis) -> float:
    """How sure we are of the repair. Two causes with one repair need not be told apart."""
    repair = CAUSES[hypothesis.cause].action, hypothesis.component
    same = [
        h.confidence
        for h in diagnosis.hypotheses
        if h.cause in CAUSES and (CAUSES[h.cause].action, h.component) == repair
    ]
    sure = max(hypothesis.confidence, sum(same))
    other = second_fault(hypothesis, diagnosis)
    return min(1.0, sure / max(1e-9, 1 - other.confidence) if other else sure)


def second_fault(hypothesis: Hypothesis, diagnosis: Diagnosis) -> Hypothesis | None:
    """Another cause that looks true as well, rather than instead.

    One fault cannot leave two unrelated telling clues in two unconnected places. Such a pair
    must not lower the confidence in each other. Neighbours stay rivals, because the trouble of
    one easily shows on the other, and so does the same cause seen in two places.
    """
    if not proven(hypothesis, diagnosis):
        return None
    for h in diagnosis.hypotheses:
        apart = not connected(h.component, hypothesis.component)
        if h.cause in CAUSES and h.cause != hypothesis.cause and apart and h.confidence >= 0.1:
            return h if proven(h, diagnosis) else None
    return None


def connected(a: str, b: str) -> bool:
    """Same component, direct neighbours, or a link and one of its ends."""
    ends_a, ends_b = set(a.split("->")), set(b.split("->"))
    return bool(ends_a & ends_b) or any({x, y} & ends_a and {x, y} & ends_b for x, y in EDGES)


def best_repair(diagnosis: Diagnosis) -> Hypothesis | None:
    """The likeliest cause of the likeliest repair, or None if nothing known fits."""
    known = [h for h in diagnosis.hypotheses if h.cause in CAUSES]
    return max(known, key=lambda h: repair_confidence(h, diagnosis), default=None)


def proven(hypothesis: Hypothesis, diagnosis: Diagnosis) -> bool:
    """True if a telling clue was seen for this cause, or for another with the same repair."""
    return bool(proofs(hypothesis, diagnosis))


def proofs(hypothesis: Hypothesis, diagnosis: Diagnosis) -> frozenset[str]:
    """The telling clues seen for this cause, or for another with the same repair."""
    seen = {e.feature for e in diagnosis.evidence if e.component == hypothesis.component}
    repair = CAUSES[hypothesis.cause].action
    same = {h.cause for h in diagnosis.hypotheses
            if h.component == hypothesis.component and h.cause in CAUSES
            and CAUSES[h.cause].action == repair and h.confidence >= 0.1}  # fmt: skip
    return frozenset(seen & {p for c in same | {hypothesis.cause} for p in CAUSES[c].proof})


def telling_clues(hypothesis: Hypothesis, diagnosis: Diagnosis) -> frozenset[str]:
    """Clues for this cause that should vanish with it. A past change stays on record."""
    proof = CAUSES[hypothesis.cause].proof
    return frozenset(
        e.feature
        for e in diagnosis.evidence
        if e.component == hypothesis.component and e.feature in proof and e.source != "change"
    )


def backed_beyond_logs(hypothesis: Hypothesis, diagnosis: Diagnosis) -> bool:
    """True if metrics, traces or changes also support the hypothesis."""
    sources = {e.id: e.source for e in diagnosis.evidence}
    support = sum(
        c.weight
        for c in hypothesis.contributions
        if c.weight > 0 and sources.get(c.evidence_id) in ("metric", "trace", "change")
    )
    return support >= 1.0
