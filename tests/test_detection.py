from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pytest

from nightshift.responder.detect import median_last_axis
from nightshift.responder.group import group_alerts
from nightshift.responder.model import Alert
from tests.conftest import Session, settle

Make = Callable[..., Session]


def alert(service: str, since: int = 10, score: float = 10.0) -> Alert:
    return Alert(service, "error_rate", since, 0.5, 0.0, score, True)


def test_median_matches_numpy() -> None:
    rng = np.random.default_rng(0)
    values = rng.normal(size=(8, 11, 33))
    values[rng.random(values.shape) < 0.3] = np.nan
    assert np.allclose(median_last_axis(values), np.nanmedian(values, axis=2))
    assert np.isnan(median_last_axis(np.full((1, 4), np.nan)))[0]


@pytest.mark.parametrize("seed", [21, 22, 23])
def test_ordinary_traffic_raises_no_incident(session: Make, seed: int) -> None:
    shop, responder = session(seed=seed)
    settle(shop, responder, 200)
    assert responder.incidents == []


def test_a_busy_sale_is_not_an_incident(session: Make) -> None:
    shop, responder = session()
    shop.add_harmless("flash_sale", 60, 0.6)
    settle(shop, responder, 80)
    assert responder.incidents == []


def test_a_missing_gateway_sample_does_not_turn_growth_into_an_incident(session: Make) -> None:
    """Regression: a lost sample once made ordinary growth look like a retry storm."""
    shop, responder = session()
    shop.add_harmless("flash_sale", 60, 0.6)
    for _ in range(12):
        observation = shop.step()
        observation.metrics["gateway"].pop("rps", None) if shop.tick % 5 == 0 else None
        responder.observe(observation)
    assert responder.incidents == []


def test_one_bad_sample_is_not_an_incident(session: Make) -> None:
    shop, responder = session()
    shop.add_harmless("brief_blip", 1, 1.0)
    settle(shop, responder, 20)
    assert responder.incidents == []


@pytest.mark.parametrize("seed", range(41, 47))
def test_a_cache_that_refills_by_itself_is_not_an_incident(session: Make, seed: int) -> None:
    shop, responder = session(seed=seed)
    shop.add_harmless("small_cache_flush", 2, 0.8)
    settle(shop, responder, 40)
    assert responder.incidents == []


@pytest.mark.parametrize("kind", ["cache_stampede", "cache_eviction"])
@pytest.mark.parametrize("severity", [0.1, 0.9])
def test_a_broken_cache_is_still_noticed_quickly(session: Make, kind: str, severity: float) -> None:
    shop, responder = session()
    shop.inject(kind, "cache", severity)
    settle(shop, responder, 6)
    assert len(responder.incidents) == 1


def test_a_cache_stuck_halfway_does_not_stay_excused(session: Make) -> None:
    """It climbs a little, then stops. The grace period must run out."""
    shop, responder = session()
    fault = shop.inject("cache_stampede", "cache", 1.0)
    settle(shop, responder, 1)
    fault.severity = 0.0  # from everything lost to 60% lost, and there it stays
    settle(shop, responder, 14)
    assert len(responder.incidents) == 1


def test_an_outage_is_noticed_within_a_minute(session: Make) -> None:
    shop, responder = session()
    shop.inject("bad_deploy", "catalog", 0.8)
    settle(shop, responder, 6)
    assert len(responder.incidents) == 1


def test_a_leak_is_noticed_before_the_service_dies(session: Make) -> None:
    shop, responder = session()
    shop.inject("memory_leak", "auth", 0.5)
    while not responder.incidents:
        settle(shop, responder, 1)
        assert shop.tick < 140
    assert shop.services["auth"].memory < 0.85 and shop.services["auth"].restarts == 0


def test_related_alerts_become_one_incident() -> None:
    groups = group_alerts([alert("payments"), alert("orders"), alert("gateway")])
    assert len(groups) == 1 and len(groups[0]) == 3


def test_alerts_far_apart_in_time_or_graph_stay_separate() -> None:
    assert len(group_alerts([alert("payments", 10), alert("orders", 90)])) == 2
    assert len(group_alerts([alert("payments"), alert("cache")])) == 2


def test_cascade_is_one_incident_not_many(session: Make) -> None:
    shop, responder = session()
    shop.inject("lock_contention", "database", 0.9)
    settle(shop, responder, 6)
    assert len(responder.incidents) == 1
    assert len(responder.incidents[0].services) >= 4
