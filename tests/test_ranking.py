from __future__ import annotations

from collections.abc import Callable

import pytest

from nightshift.responder.evidence import CaseEvidence, ancestors
from nightshift.responder.model import Diagnosis
from nightshift.responder.rank import Ranker, Signatures, discount_repeats, learn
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
    once = discount_repeats({"latency": 3.0})
    thrice = discount_repeats({"latency": 3.0, "slow_inside": 3.0, "workers_busy": 3.0})
    assert sum(once.values()) == 3.0
    assert sum(thrice.values()) < 5.0
