"""Changes that nobody wrote down: version 2 missed nine of them, because it saw no trace."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from nightshift.contracts import READING_DELAY, ChangeEvent, Observation
from nightshift.evaluation.scenarios import build
from nightshift.evaluation.simulate import run_scenario
from nightshift.responder.evidence import CaseEvidence, _from_changes
from nightshift.responder.history import History
from nightshift.responder.model import Contribution, Diagnosis, Evidence, Hypothesis
from nightshift.responder.runbook import CAUSES
from nightshift.responder.safety import SafeActuator
from nightshift.sim.engine import Shop, ShopSettings
from tests.conftest import Session, settle
from tests.test_safety import Recorder

Make = Callable[..., Session]
CHANGES = [
    ("bad_deploy", "cart", "rollback_deploy"),
    ("slow_deploy", "catalog", "rollback_deploy"),
    ("bad_config", "payments", "revert_config"),
]


# --- the simulator ------------------------------------------------------------------------


def changes(shop: Shop, ticks: int) -> list[ChangeEvent]:
    return [c for _ in range(ticks) for c in shop.step().changes]


def quiet_shop(**settings: float) -> Shop:
    options = {"decoy_changes": 0.0, "reading_loss": 0.0} | settings
    return Shop(ShopSettings(seed=4, **options))  # type: ignore[arg-type]


@pytest.mark.parametrize(("unrecorded", "listed"), [(0.0, 1), (1.0, 0)])
def test_a_service_reports_what_it_runs_whether_or_not_the_change_was_listed(
    unrecorded: float, listed: int
) -> None:
    shop = quiet_shop(unrecorded=unrecorded)
    shop.inject("bad_deploy", "cart")
    seen = changes(shop, READING_DELAY + 1)
    assert [c.kind for c in seen].count("deploy") == listed
    assert [(c.service, c.kind) for c in seen if c.kind.startswith("running")] == [
        ("cart", "running-release")
    ]


def test_a_fault_that_is_no_change_is_not_reported_as_one() -> None:
    shop = quiet_shop()
    shop.inject("crash_loop", "cart")
    assert changes(shop, 30) == []


def test_readings_can_be_lost() -> None:
    shop = quiet_shop(reading_loss=1.0, unrecorded=1.0)
    shop.inject("bad_deploy", "cart")
    assert changes(shop, 30) == []


def test_harmless_changes_go_unlisted_too() -> None:
    """Otherwise an unlisted change would give the answer away."""
    shop = quiet_shop(decoy_changes=0.2, unrecorded=0.3)
    seen = changes(shop, 400)
    written = {(c.service, c.summary.split()[-1]) for c in seen if c.kind == "deploy"}
    running = {(c.service, c.summary.split()[-1]) for c in seen if c.kind == "running-release"}
    assert len(running - written) > 5 and len(running & written) > 5


# --- the evidence -------------------------------------------------------------------------


def levels(*events: ChangeEvent, onset: int = 100) -> dict[str, int]:
    history, case = History(), CaseEvidence()
    for tick in range(onset + 10):
        now = tuple(e for e in events if e.tick == tick)
        history.add(Observation(tick, {}, changes=now), trusted=True)
    _from_changes(case, history, onset)
    return {f: level for f, level in case.levels["cart"].items() if level}


def listed(tick: int, version: str = "v7") -> ChangeEvent:
    return ChangeEvent("C001", tick, "cart", "deploy", f"released {version}")


def reading(tick: int, version: str = "v7") -> ChangeEvent:
    return ChangeEvent("V001", tick, "cart", "running-release", f"now runs release {version}")


def test_a_release_missing_from_the_change_list_is_evidence() -> None:
    assert levels(reading(100)) == {"recent_unlisted_deploy": 1}


def test_a_listed_release_is_counted_once() -> None:
    assert levels(listed(97), reading(101)) == {"recent_deploy": 1}


def test_a_reading_that_comes_late_is_matched_to_its_old_entry() -> None:
    assert levels(listed(84), reading(90)) == {}


def test_another_release_on_the_list_does_not_explain_this_one() -> None:
    found = levels(listed(95, "v6"), reading(100, "v7"))
    assert found == {"recent_deploy": 1, "recent_unlisted_deploy": 1}


def test_a_change_long_before_or_well_after_the_start_is_ignored() -> None:
    assert levels(reading(60)) == {} == levels(reading(109))


# --- the safety gate ----------------------------------------------------------------------


@pytest.mark.parametrize("cause", ["bad_deploy", "slow_deploy", "bad_config", "key_mismatch"])
def test_an_unlisted_change_alone_never_lets_a_fix_run_unasked(cause: str) -> None:
    clue = next(p for p in CAUSES[cause].proof if p.startswith("recent_unlisted"))
    where = "auth"
    found = Evidence("E1", "change", where, clue, 1, "auth now runs something unlisted")
    guess = Hypothesis(where, cause, 9.0, 0.99, (Contribution("E1", found.text, 4.0),))
    diagnosis, recorder = Diagnosis(100, (guess,), (found,)), Recorder()
    gate = SafeActuator(recorder)
    verdict = gate.review("I", 100, guess, diagnosis)
    assert verdict.allowed and verdict.needs_approval and "change list" in verdict.reasons[0]
    assert gate.run("I", 100, guess, diagnosis).status == "rejected" and recorder.ran == []


@pytest.mark.parametrize("clue", ["recent_deploy", "recent_unlisted_deploy"])
def test_a_change_is_no_reason_to_ask_when_unknown_fits_better(clue: str) -> None:
    """Changes happen all the time. One just before an unknown fault must not invite a guess."""
    found = Evidence("E1", "change", "cart", clue, 1, "cart was released")
    guess = Hypothesis("cart", "bad_deploy", 1.0, 0.43, (Contribution("E1", found.text, 4.0),))
    gate = SafeActuator(Recorder())

    def asks(unknown_on: str, *more: Evidence) -> bool:
        unknown = Hypothesis(unknown_on, "unknown", 1.2, 0.55)
        return gate.review("I", 100, guess, Diagnosis(100, (unknown, guess), (found, *more))).allowed

    assert not asks("cart")
    assert asks("auth")  # a second fault elsewhere says nothing about this one
    config = Evidence("E2", "log", "cart", "log_config", 2, "invalid setting")
    setting = Hypothesis("cart", "bad_config", 1.0, 0.43, (Contribution("E2", config.text, 4.0),))
    unknown = Hypothesis("cart", "unknown", 1.2, 0.55)
    assert gate.review("I", 100, setting, Diagnosis(100, (unknown, setting), (config,))).allowed


# --- from fault to fix --------------------------------------------------------------------


@pytest.mark.parametrize("seed", [21, 22, 23])
@pytest.mark.parametrize(("kind", "component", "action"), CHANGES)
def test_a_silent_unlisted_change_is_found_and_the_right_fix_proposed(
    session: Make, kind: str, component: str, action: str, seed: int
) -> None:
    """What the nine missed cases had in common: no list entry and no useful log line."""
    shop, responder = session(seed=seed, telltale=0.0, unrecorded=1.0, reading_loss=0.0)
    shop.inject(kind, component, 0.6)
    while responder.pending is None:
        settle(shop, responder, 1)
        assert shop.tick < 130, "never asked"
    proposed = responder.proposal
    assert proposed is not None
    assert (CAUSES[proposed.cause].action, proposed.component) == (action, component)
    responder.approve()
    settle(shop, responder, 1)
    assert not shop.active_faults


@pytest.mark.parametrize("seed", [21, 22, 23])
def test_with_no_trace_at_all_it_still_does_not_guess(session: Make, seed: int) -> None:
    """If even the reading is lost, this is an unknown fault. Nothing may run unasked."""
    shop, responder = session(seed=seed, telltale=0.0, unrecorded=1.0, reading_loss=1.0)
    shop.inject("bad_deploy", "cart", 0.6)
    settle(shop, responder, 60)
    assert not any(not a.approved_by_human for i in responder.incidents for a in i.attempts)
    top = responder.incidents[0].diagnoses[0].top
    assert top is not None and (top.cause == "unknown" or top.confidence < 0.8)


def test_stress_practice_has_what_it_promises() -> None:
    rows = build("stress")
    silent = [s for s in rows if s.group == "single"]
    assert all(s.settings.telltale == 0 and s.settings.unrecorded == 1 for s in silent)
    strangers = [s for s in rows if s.group == "novel"]
    assert all(s.coincidence and s.hidden == s.faults[0].kind for s in strangers)
    assert {s.coincidence[1] for s in strangers if s.coincidence} == {True, False}


def test_a_coincidence_reaches_the_shop() -> None:
    scenario = next(s for s in build("stress") if s.coincidence and not s.coincidence[1])
    assert run_scenario(scenario).detected
