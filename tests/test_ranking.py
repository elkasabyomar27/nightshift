from __future__ import annotations

from collections.abc import Callable

import pytest

from nightshift.evaluation.fit import Look, fit_weights
from nightshift.responder.evidence import CaseEvidence, ancestors
from nightshift.responder.model import Diagnosis
from nightshift.responder.rank import Ranker, Signatures, learn
from tests.conftest import Session, settle

Make = Callable[..., Session]


def diagnose(make: Make, kind: str, component: str, severity: float = 0.7) -> Diagnosis:
    shop, responder = make()
    shop.inject(kind, component, severity)
    while not (responder.incidents and responder.incidents[0].diagnoses):
        settle(shop, responder, 1)
        assert shop.tick < 200, "never diagnosed"
    return responder.incidents[0].diagnoses[0]


def test_ancestors_follow_the_graph() -> None:
    assert ancestors("payments") == {"orders", "gateway"}
    assert ancestors("gateway") == set()


@pytest.mark.parametrize(
    ("kind", "component"),
    [
        ("slow_query", "database"),
        ("bad_deploy", "cart"),
        ("expired_certificate", "payments"),
        ("network_delay", "orders->payments"),
        ("cache_stampede", "cache"),
        ("provider_outage", "payments"),
    ],
)
def test_clear_cases_are_ranked_first(session: Make, kind: str, component: str) -> None:
    top = diagnose(session, kind, component).top
    assert top is not None and top.key == (component, kind)


def test_the_loud_victim_is_not_blamed(session: Make) -> None:
    """Orders fails just as hard as payments here, but payments is the cause."""
    top = diagnose(session, "bad_config", "payments", 1.0).top
    assert top is not None and top.component == "payments"


def test_every_conclusion_points_to_real_evidence(session: Make) -> None:
    diagnosis = diagnose(session, "expired_certificate", "auth")
    known = {e.id for e in diagnosis.evidence}
    top = diagnosis.top
    assert top is not None
    cited = [c.evidence_id for c in top.contributions if c.evidence_id]
    assert len(cited) >= 3 and set(cited) <= known
    assert any(e.refs for e in diagnosis.evidence)


def test_confidences_are_probabilities_in_order(session: Make) -> None:
    found = [h.confidence for h in diagnose(session, "slow_query", "database").hypotheses]
    assert found == sorted(found, reverse=True) and 0 < sum(found) <= 1.0001


def test_ruled_out_causes_are_not_proposed_again() -> None:
    case = CaseEvidence()
    case.note("cart", "errors", 2, "metric", "x")
    ranker = Ranker(Signatures.load())
    top = ranker.rank(case, 0).top
    assert top is not None
    again = ranker.rank(case, 0, exclude={top.key})
    assert top.key not in {h.key for h in again.hypotheses}


def test_learning_prefers_features_that_separate_the_cause() -> None:
    guilty, bystander = {"errors": 2, "recent_deploy": 1}, {"errors": 2, "recent_deploy": 0}
    examples = [({"cart": guilty, "gateway": bystander}, [("cart", "bad_deploy")])] * 20
    weights = learn(examples)["bad_deploy"]
    assert weights["recent_deploy"][1] > 1.5
    assert abs(weights["errors"][2]) < 0.2


def test_restating_one_fact_does_not_count_as_new_proof() -> None:
    """Three clues that always appear together must not add up to three proofs."""

    def strength(clues: list[str]) -> float:
        guilty, calm = dict.fromkeys(clues, 2), dict.fromkeys(clues, 0)
        levels = {"cart": guilty, "gateway": calm}
        start = learn([(levels, [("cart", "bad_deploy")])] * 30)
        fitted = fit_weights([Look(levels, (("cart", "bad_deploy"),))] * 30, start, steps=60)
        return sum(w[2] for w in fitted["bad_deploy"].values())

    assert strength(["latency", "slow_inside", "workers_busy"]) < 2.5 * strength(["latency"])


def lossy(calls: int, lost: int, wait: int = 1) -> CaseEvidence:
    """A slow link from orders to payments, seen through some number of calls."""
    case, wire = CaseEvidence(), "orders->payments"
    case.note("orders", "latency", 1, "metric", "slow")
    case.note(wire, "slow_wire", wait, "trace", "slow link")
    case.note(wire, "lost_calls", 0 if not lost else 2 if lost / calls > 0.3 else 1, "trace", "lost")
    case.note(wire, "none_lost", 0 if lost else 2 if calls >= 25 else int(calls >= 10), "trace", "")
    return case


def test_delay_and_loss_are_told_apart_by_the_calls_that_arrive() -> None:
    ranker = Ranker(Signatures.load())

    def lead(case: CaseEvidence) -> float:
        found = {h.cause: h.score for h in ranker.score_all(case) if "->" in h.component
                 and h.component == "orders->payments"}  # fmt: skip
        return found["network_delay"] - found["packet_loss"]

    few, many = lead(lossy(5, 0)), lead(lossy(30, 0))
    assert many > few + 0.5  # nothing lost out of thirty says more than out of five
    assert lead(lossy(30, 6)) < 0


@pytest.mark.parametrize("seed", [31, 32, 33])
@pytest.mark.parametrize("kind", ["slow_query", "noisy_neighbour"])
def test_a_silent_slow_query_or_noisy_neighbour_is_named_or_left_open(
    session: Make, kind: str, seed: int
) -> None:
    """Without a word in the logs it must be right, or say that it cannot tell."""
    diagnosis = diagnose(lambda: session(seed=seed, telltale=0.0), kind, "database", 0.4)
    top = diagnosis.top
    assert top is not None and top.component == "database"
    assert top.cause == kind or (diagnosis.rival is not None and top.confidence < 0.6)
