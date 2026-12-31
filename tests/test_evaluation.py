from __future__ import annotations

from nightshift.evaluation.baselines import deepest_alerting, loudest_service
from nightshift.evaluation.scenarios import PlannedFault, Scenario, build
from nightshift.evaluation.score import _confidence, exact, placed, rate, same_place, summarise, useless
from nightshift.evaluation.simulate import Run, run_scenario
from nightshift.evaluation.versus import side_by_side
from nightshift.responder.model import Alert
from nightshift.sim.engine import ShopSettings


def run(truth: list[tuple[str, str]], ranking: list[tuple[str, str, float]]) -> Run:
    return Run("x", "single", truth, "", 100, detected=bool(ranking), ranking=ranking)


def test_a_missed_incident_counts_as_wrong() -> None:
    assert not exact(run([("cart", "bad_deploy")], []), 1)


def test_either_end_of_a_link_counts_as_the_right_place() -> None:
    assert same_place("orders", "orders->payments") and same_place("orders->payments", "payments")
    assert not same_place("cart", "orders->payments")
    assert placed(run([("a->b", "packet_loss")], [("b", "bad_deploy", 0.9)]), 1)


def test_interval_is_sensible_at_the_edges() -> None:
    perfect = rate([True] * 20)
    assert perfect["value"] == 1.0 and 0.8 < perfect["low"] < 1.0
    assert rate([])["value"] is None


def test_scenarios_are_reproducible() -> None:
    assert build("dev") == build("dev")


def test_baselines_follow_their_names() -> None:
    alerts = [
        Alert("gateway", "error_rate", 5, 0.5, 0, 90, True),
        Alert("payments", "error_rate", 6, 0.5, 0, 20, True),
        Alert("orders", "error_rate", 5, 0.5, 0, 40, True),
    ]
    assert loudest_service(alerts)[0] == "gateway"
    assert deepest_alerting(alerts)[0] == "payments"


def test_an_approved_useless_fix_is_still_counted() -> None:
    fixed = run([("cart", "x")], [("cart", "unknown", 0.6)])
    fixed.actions = [("restart_service", "cart", True, False)]
    assert useless(fixed) and not useless(fixed, unattended=True)
    fixed.actions = [("restart_service", "cart", False, True)]
    assert not useless(fixed)


def test_confidence_summary_rewards_honesty() -> None:
    def runs(said: float, right: int) -> list[Run]:
        return [run([("cart", "a")], [("cart", "a" if i < right else "b", said)]) for i in range(10)]

    honest, boastful = _confidence(runs(0.7, 7)), _confidence(runs(0.99, 7))
    assert honest["calibration_error"] < 0.01 < boastful["calibration_error"]
    assert honest["brier"] < boastful["brier"]


def test_the_comparison_does_not_hide_what_got_worse() -> None:
    def summary(fixed: int, useless: int) -> dict:
        truth = [("cart", "bad_deploy")]
        known = [run(truth, [("cart", "bad_deploy", 0.9)]) for _ in range(20)]
        for i, r in enumerate(known):
            r.all_cleared = r.healthy_at_end = i < fixed
        novel = [Run("n", "novel", [("cart", "clock_skew")], "", 9, detected=True) for _ in range(20)]
        for r in novel[:useless]:
            r.actions = [("restart_service", "cart", False, False)]
        return summarise([*known, *novel])

    rows = {r["label"]: r for r in side_by_side(summary(20, 15), summary(5, 0))}
    better = rows["Unknown fault: ran a useless fix without asking"]
    worse = rows["Known faults: fixed"]
    assert (better["verdict"], better["clear"]) == ("better", True)
    assert (worse["verdict"], worse["clear"]) == ("worse", True)
    assert rows["bad_deploy: fixed, of 20"]["verdict"] == "worse"


def test_a_hidden_cause_is_never_named() -> None:
    scenario = next(s for s in build("tune") if s.hidden == "dns_failure")
    result = run_scenario(scenario)
    assert result.ranking and "dns_failure" not in {cause for _, cause, _ in result.ranking}


def test_a_fault_outside_the_runbook_runs_end_to_end() -> None:
    """Only checks that nothing breaks. How well it does is left to the held-out run."""
    planned = PlannedFault("clock_skew", "cart", 1.0, 1)
    scenario = Scenario("smoke", "novel", ShopSettings(seed=5), 80, (planned,))
    assert summarise([run_scenario(scenario)])["counts"]["novel"] == 1
