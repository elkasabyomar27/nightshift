from __future__ import annotations

from nightshift.evaluation.baselines import deepest_alerting, loudest_service
from nightshift.evaluation.scenarios import PlannedFault, Scenario, build
from nightshift.evaluation.score import exact, placed, rate, same_place, summarise
from nightshift.evaluation.simulate import Run, run_scenario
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


def test_a_fault_outside_the_runbook_runs_end_to_end() -> None:
    """Only checks that nothing breaks. How well it does is left to the held-out run."""
    planned = PlannedFault("clock_skew", "cart", 1.0, 1)
    scenario = Scenario("smoke", "novel", ShopSettings(seed=5), 80, (planned,))
    assert summarise([run_scenario(scenario)])["counts"]["novel"] == 1
