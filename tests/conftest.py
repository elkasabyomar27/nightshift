from __future__ import annotations

from collections.abc import Callable

import pytest

from nightshift.contracts import Observation
from nightshift.responder.agent import Responder
from nightshift.sim.engine import Shop, ShopSettings

Session = tuple[Shop, Responder]


def settle(shop: Shop, responder: Responder, ticks: int) -> list[Observation]:
    seen = []
    for _ in range(ticks):
        seen.append(shop.step())
        responder.observe(seen[-1])
    return seen


@pytest.fixture
def session() -> Callable[..., Session]:
    """A shop with an hour of normal history behind it, and a responder watching."""

    def make(seed: int = 11, ticks: int = 80, **settings: object) -> Session:
        options: dict[str, object] = {"start_hour": 11.0, "telltale": 1.0, "decoy_changes": 0.0,
                                      "red_herrings": 0.0, "unrecorded": 0.0}  # fmt: skip
        shop = Shop(ShopSettings(seed=seed, **(options | settings)))  # type: ignore[arg-type]
        responder = Responder(shop)
        settle(shop, responder, ticks)
        return shop, responder

    return make
