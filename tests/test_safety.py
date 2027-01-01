from __future__ import annotations

from collections.abc import Callable

import pytest

from nightshift.contracts import ActionResult
from nightshift.responder.model import Contribution, Diagnosis, Evidence, Hypothesis, Phase
from nightshift.responder.runbook import ACTIONS, CAUSES
from nightshift.responder.safety import MAX_ATTEMPTS, SafeActuator, repair_confidence
from tests.conftest import Session, settle

Make = Callable[..., Session]


class Recorder:
    def __init__(self) -> None:
        self.ran: list[tuple[str, str]] = []

    def execute(self, action: str, target: str) -> ActionResult:
        self.ran.append((action, target))
        return ActionResult("executed", "ok")


def case(
    cause: str,
    component: str,
    confidence: float = 0.95,
    source: str = "metric",
    proof: bool = True,
) -> tuple[Hypothesis, Diagnosis]:
    clue = CAUSES[cause].proof[0] if proof and cause in CAUSES else "errors"
    evidence = Evidence("E1", source, component, clue, 2, "it is broken")  # type: ignore[arg-type]
    hypothesis = Hypothesis(
        component, cause, 9.0, confidence, (Contribution("E1", "it is broken", 3.0),)
    )
    return hypothesis, Diagnosis(100, (hypothesis,), (evidence,))


@pytest.fixture
def gate() -> tuple[SafeActuator, Recorder]:
    recorder = Recorder()
    return SafeActuator(recorder), recorder


def test_low_risk_action_runs_alone(gate: tuple[SafeActuator, Recorder]) -> None:
    safe, recorder = gate
    assert safe.run("I", 100, *case("bad_deploy", "cart")).status == "executed"
    assert recorder.ran == [("rollback_deploy", "cart")]


@pytest.mark.parametrize("cause", [c.name for c in CAUSES.values() if ACTIONS[c.action].risk == "high"])
def test_risky_actions_are_refused_without_approval(
    gate: tuple[SafeActuator, Recorder], cause: str
) -> None:
    safe, recorder = gate
    hypothesis, diagnosis = case(cause, CAUSES[cause].where[0])
    assert safe.run("I", 100, hypothesis, diagnosis).status == "rejected"
    assert safe.run("I", 100, hypothesis, diagnosis, "guess").status == "rejected"
    assert recorder.ran == []
    token = safe.approve(hypothesis)
    assert safe.run("I", 100, hypothesis, diagnosis, token).status == "executed"


def test_approval_covers_one_action_once(gate: tuple[SafeActuator, Recorder]) -> None:
    safe, recorder = gate
    provider, locks = case("provider_outage", "payments"), case("lock_contention", "database")
    token = safe.approve(provider[0])
    assert safe.run("I", 100, *locks, token).status == "rejected"  # and the token is now spent
    assert safe.run("I", 100, *provider, token).status == "rejected"
    assert recorder.ran == []


def test_database_changes_need_approval(gate: tuple[SafeActuator, Recorder]) -> None:
    verdict = gate[0].review("I", 100, *case("disk_full", "database"))
    assert verdict.needs_approval and "database" in verdict.reasons[0]
    assert not gate[0].review("I", 100, *case("disk_full", "orders")).needs_approval


def test_low_confidence_needs_approval(gate: tuple[SafeActuator, Recorder]) -> None:
    assert gate[0].review("I", 100, *case("bad_deploy", "cart", 0.4)).needs_approval


def test_without_a_telling_clue_a_person_must_agree(gate: tuple[SafeActuator, Recorder]) -> None:
    """Errors alone fit every fault, including those not in the runbook."""
    safe, recorder = gate
    guess = case("bad_deploy", "cart", 0.99, proof=False)
    assert safe.run("I", 100, *guess).status == "rejected" and recorder.ran == []
    assert "specific" in safe.review("I", 100, *guess).reasons[0]


def test_a_mere_guess_is_not_even_proposed(gate: tuple[SafeActuator, Recorder]) -> None:
    safe, recorder = gate
    guess = case("bad_deploy", "cart", 0.35, proof=False)
    assert not safe.review("I", 100, *guess).allowed
    assert safe.run("I", 100, *guess, safe.approve(guess[0])).status == "rejected"
    assert recorder.ran == []
    assert safe.review("I", 100, *case("bad_deploy", "cart", 0.35)).allowed  # a clue: worth asking


def test_after_a_useless_fix_it_stops_acting_alone(gate: tuple[SafeActuator, Recorder]) -> None:
    safe, _ = gate
    good = case("bad_deploy", "cart")
    safe.record_outcome("I", helped=True)
    assert not safe.review("I", 100, *good).needs_approval
    safe.record_outcome("I", helped=False)
    assert safe.review("I", 100, *good).needs_approval
    assert not safe.review("another", 100, *good).needs_approval


def test_two_causes_with_one_repair_need_not_be_told_apart() -> None:
    wire = "orders->payments"
    delay = Hypothesis(wire, "network_delay", 2.0, 0.5, (Contribution("E1", "slow", 3.0),))
    loss = Hypothesis(wire, "packet_loss", 1.9, 0.45)
    evidence = Evidence("E1", "trace", wire, "slow_wire", 2, "slow")
    both = Diagnosis(100, (delay, loss), (evidence,))
    assert repair_confidence(delay, both) == pytest.approx(0.95)
    assert both.rival is loss
    assert not SafeActuator(Recorder()).review("I", 100, delay, both).needs_approval


def test_two_unconnected_proven_faults_do_not_cast_doubt_on_each_other() -> None:
    def pair(where: str, proof: bool = True) -> float:
        a, b = Hypothesis("catalog", "bad_deploy", 2, 0.55), Hypothesis(where, "disk_full", 2, 0.42)
        seen = [Evidence("E1", "change", "catalog", "recent_deploy", 1, "released")]
        if proof:
            seen.append(Evidence("E2", "metric", where, "disk_growth", 2, "disk is full"))
        return repair_confidence(a, Diagnosis(100, (a, b), tuple(seen)))

    assert pair("payments") > 0.9
    assert pair("payments", proof=False) == pytest.approx(0.55)
    assert pair("database") == pytest.approx(0.55)  # catalog calls the database: one may cause both


def test_it_says_so_when_it_cannot_tell(session: Make) -> None:
    """Failing requests, nothing in the logs, and two changes that nobody listed: both fit."""
    shop, responder = session(telltale=0.0, unrecorded=1.0, reading_loss=0.0)
    shop.harmless_change("payments", "deploy", listed=False)
    shop.inject("bad_config", "payments", 0.8)
    settle(shop, responder, 30)
    incident = responder.incidents[0]
    assert incident.attempts == [] and shop.active_faults
    assert any(s.title.startswith("Cannot tell") for s in incident.steps)


def test_it_hands_over_when_no_change_shows_anywhere(session: Make) -> None:
    """The report of the new settings got lost too. That looks like an unknown fault."""
    shop, responder = session(telltale=0.0, unrecorded=1.0, reading_loss=1.0)
    shop.inject("bad_config", "payments", 0.8)
    settle(shop, responder, 30)
    incident = responder.incidents[0]
    assert incident.attempts == [] and incident.outcome == "handed over"
    assert incident.diagnoses[0].top.cause == "unknown"


@pytest.mark.parametrize("kind", ["clock_skew", "descriptor_exhaustion"])
def test_a_fault_outside_the_runbook_is_never_fixed_by_guessing(session: Make, kind: str) -> None:
    shop, responder = session()
    shop.inject(kind, "cart", 0.8)
    settle(shop, responder, 80)
    incident = responder.incidents[0]
    assert incident.phase in (Phase.ESCALATED, Phase.AWAITING_APPROVAL)
    assert not any(not a.approved_by_human for a in incident.attempts)


def test_logs_alone_never_authorise_an_action(gate: tuple[SafeActuator, Recorder]) -> None:
    assert gate[0].review("I", 100, *case("bad_deploy", "cart", source="log")).needs_approval


def test_unknown_or_impossible_causes_are_refused(gate: tuple[SafeActuator, Recorder]) -> None:
    safe, recorder = gate
    for cause, where in (("unknown", "cart"), ("rm -rf", "cart"), ("cache_stampede", "cart")):
        assert safe.run("I", 100, *case(cause, where)).status == "rejected"
    assert recorder.ran == []


def test_cooldown_and_attempt_limit(gate: tuple[SafeActuator, Recorder]) -> None:
    safe, recorder = gate
    good = case("bad_deploy", "cart")
    assert safe.run("I", 100, *good).status == "executed"
    assert safe.run("I", 101, *good).status == "rejected"
    for n in range(1, 6):
        safe.run("I", 100 + 10 * n, *good)
    assert len(recorder.ran) == MAX_ATTEMPTS


def test_whole_loop_fixes_and_verifies(session: Make) -> None:
    shop, responder = session()
    shop.inject("bad_config", "catalog", 0.8)
    settle(shop, responder, 40)
    incident = responder.incidents[0]
    assert incident.outcome == "fixed" and not shop.active_faults
    assert [a.outcome for a in incident.attempts] == ["recovered"]


def test_whole_loop_waits_for_a_person(session: Make) -> None:
    shop, responder = session()
    shop.inject("provider_outage", "payments", 1.0)
    settle(shop, responder, 60)
    assert responder.incidents[0].phase is Phase.AWAITING_APPROVAL
    assert shop.active_faults  # nothing happened behind our back
    assert responder.approve()
    settle(shop, responder, 25)
    assert responder.incidents[0].outcome == "fixed"


def test_declining_hands_over_without_acting(session: Make) -> None:
    shop, responder = session()
    shop.inject("provider_outage", "payments", 1.0)
    settle(shop, responder, 20)
    assert responder.decline()
    settle(shop, responder, 3)
    assert responder.incidents[0].phase is Phase.ESCALATED
    assert responder.incidents[0].attempts == [] and shop.active_faults


def test_two_faults_are_fixed_one_after_the_other(session: Make) -> None:
    shop, responder = session()
    shop.inject("bad_deploy", "catalog", 0.8)
    shop.inject("expired_certificate", "payments", 1.0)
    settle(shop, responder, 90)
    assert not shop.active_faults
    assert len(responder.incidents[0].attempts) == 2


def test_a_full_disk_is_recognised_as_the_second_fault(session: Make) -> None:
    """By the second look the disk is no longer filling. Version 1 gave up here."""
    shop, responder = session()
    shop.inject("bad_deploy", "catalog", 0.8)
    shop.inject("disk_full", "orders", 0.6)
    settle(shop, responder, 100)
    assert not shop.active_faults
    assert responder.incidents[0].attempts[-1].action == "free_disk_space"
