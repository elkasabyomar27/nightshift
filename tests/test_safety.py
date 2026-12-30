from __future__ import annotations

from collections.abc import Callable

import pytest

from nightshift.contracts import ActionResult
from nightshift.responder.model import Contribution, Diagnosis, Evidence, Hypothesis, Phase
from nightshift.responder.runbook import ACTIONS, CAUSES
from nightshift.responder.safety import MAX_ATTEMPTS, SafeActuator
from tests.conftest import Session, settle

Make = Callable[..., Session]


class Recorder:
    def __init__(self) -> None:
        self.ran: list[tuple[str, str]] = []

    def execute(self, action: str, target: str) -> ActionResult:
        self.ran.append((action, target))
        return ActionResult("executed", "ok")


def case(
    cause: str, component: str, confidence: float = 0.95, source: str = "metric"
) -> tuple[Hypothesis, Diagnosis]:
    evidence = Evidence("E1", source, component, "errors", 2, "it is broken")  # type: ignore[arg-type]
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
