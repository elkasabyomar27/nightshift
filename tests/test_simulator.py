from __future__ import annotations

import pytest

from nightshift.contracts import DEPENDENCIES
from nightshift.evaluation.scenarios import build
from nightshift.sim.engine import Shop, ShopSettings, daily_demand
from nightshift.sim.faults import FAULTS, KNOWN_KINDS, REPAIRS
from nightshift.sim.shop import CALLS


def run(shop: Shop, ticks: int) -> None:
    for _ in range(ticks):
        shop.step()


def shop(seed: int = 5, hour: float = 11.0) -> Shop:
    made = Shop(ShopSettings(seed=seed, start_hour=hour))
    run(made, 30)
    return made


def test_same_seed_gives_identical_telemetry() -> None:
    a, b = Shop(ShopSettings(seed=9)), Shop(ShopSettings(seed=9))
    a.inject("slow_query", "database")
    b.inject("slow_query", "database")
    assert [a.step() for _ in range(40)] == [b.step() for _ in range(40)]


def test_different_seeds_differ() -> None:
    assert Shop(ShopSettings(seed=1)).step() != Shop(ShopSettings(seed=2)).step()


def test_a_fault_does_not_reshuffle_the_noise() -> None:
    """Metrics of a service the fault cannot touch stay bit-for-bit the same."""
    calm, broken = shop(), shop()
    broken.inject("bad_deploy", "payments")
    assert calm.step().metrics["cache"] == broken.step().metrics["cache"]


def test_traffic_follows_the_day() -> None:
    settings = ShopSettings(start_hour=0)
    night, noon = daily_demand(settings, 4 * 360), daily_demand(settings, 13 * 360)
    assert noon > 2 * night


def test_call_table_matches_published_graph() -> None:
    assert {(a, b) for a, bs in DEPENDENCIES.items() for b in bs} == set(CALLS)


def test_errors_climb_from_payments_to_the_front_door() -> None:
    s = shop()
    s.inject("bad_deploy", "payments", 1.0)
    run(s, 5)
    assert s.services["orders"].error > 0.4
    assert s.services["gateway"].error > 0.02
    assert s.services["catalog"].error < 0.01


def test_losing_the_cache_floods_the_database() -> None:
    s = shop()
    before = s.services["database"].rps
    s.inject("cache_stampede", "cache", 1.0)
    run(s, 10)
    assert s.services["database"].rps > 2 * before


@pytest.mark.parametrize("kind", list(FAULTS))
def test_every_fault_changes_something_measurable_and_has_a_repair(kind: str) -> None:
    target = FAULTS[kind].targets[0]
    calm, broken = shop(), shop()
    broken.inject(kind, target, 1.0)
    run(calm, 25)
    run(broken, 25)
    calm_state = [(x.error, x.latency_ms, x.memory, x.disk, x.rps) for x in calm.services.values()]
    now = [(x.error, x.latency_ms, x.memory, x.disk, x.rps) for x in broken.services.values()]
    assert calm_state != now
    fix = next(a for a, kinds in REPAIRS.items() if kind in kinds)
    broken.execute(fix, target)
    assert not broken.active_faults


def test_the_wrong_repair_does_not_help() -> None:
    s = shop()
    s.inject("expired_certificate", "payments", 1.0)
    run(s, 5)
    result = s.execute("restart_service", "payments")
    run(s, 10)
    assert result.status == "executed"  # it ran, and it says nothing about being wrong
    assert "wrong" not in result.message
    assert s.active_faults and s.services["orders"].error > 0.5


def test_a_repair_only_works_on_the_right_component() -> None:
    s = shop()
    s.inject("bad_deploy", "cart", 1.0)
    s.execute("rollback_deploy", "catalog")
    assert s.active_faults == (("cart", "bad_deploy"),)


def test_unknown_actions_and_targets_are_rejected() -> None:
    s = shop()
    assert s.execute("rm -rf /", "database").status == "rejected"
    assert s.execute("restart_service", "database; drop table").status == "rejected"


def test_heldout_never_overlaps_practice() -> None:
    splits = ("train", "dev", "learn", "calibrate", "tune", "stress")
    practice = {s.settings.seed for split in splits for s in build(split)}  # type: ignore[arg-type]
    heldout = [*build("heldout"), *build("fresh"), *build("fresh3")]
    assert len({s.settings.seed for s in heldout}) == len(heldout)
    assert practice.isdisjoint(s.settings.seed for s in heldout)
    assert {s.settings.log_style for s in heldout} == {"b"}
    assert all(s.settings.log_style == "a" for s in [*build("dev"), *build("tune"), *build("learn")])
    unseen = {"slow_storage", "connection_quota"}
    assert unseen <= {k for s in build("fresh3") for _, k in s.truth}
    assert not unseen & {k for split in splits for s in build(split) for _, k in s.truth}  # type: ignore[arg-type]
    assert {k for s in build("train") for _, k in s.truth} == set(KNOWN_KINDS)
