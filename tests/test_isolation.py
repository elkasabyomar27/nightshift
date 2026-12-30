"""The responder must never see which fault was injected."""

from __future__ import annotations

import ast
from dataclasses import fields
from pathlib import Path

import pytest

import nightshift
from nightshift.contracts import ActionResult, Actuator, Observation
from nightshift.responder.agent import Responder
from nightshift.sim.engine import Shop, ShopSettings
from nightshift.sim.faults import FAULTS, HARMLESS

ROOT = Path(nightshift.__file__).parent


@pytest.mark.parametrize("package", ["responder", "ai"])
def test_package_never_imports_the_simulator_or_the_evaluation(package: str) -> None:
    for path in (ROOT / package).glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                assert node.level == 0
                names = [node.module or "", *(f"{node.module}.{a.name}" for a in node.names)]
            for name in names:
                assert not name.startswith(("nightshift.sim", "nightshift.evaluation")), path


def test_observation_has_no_room_for_an_answer() -> None:
    assert {f.name for f in fields(Observation)} == {"tick", "metrics", "logs", "spans", "changes"}
    assert {f.name for f in fields(ActionResult)} == {"status", "message"}


@pytest.mark.parametrize("kind", [*FAULTS, *HARMLESS])
def test_no_fault_name_ever_appears_in_telemetry(kind: str) -> None:
    for style in ("a", "b"):
        shop = Shop(ShopSettings(seed=3, log_style=style, telltale=1.0))  # type: ignore[arg-type]
        if kind in FAULTS:
            shop.inject(kind, FAULTS[kind].targets[0], 1.0)
        else:
            shop.add_harmless(kind, 10, 1.0)
        for _ in range(20):
            text = repr(shop.step())
            assert not any(name in text for name in (*FAULTS, *HARMLESS) if "_" in name)


class ExecuteOnly:
    """The shop with everything but its one public action hidden."""

    __slots__ = ("execute",)

    def __init__(self, shop: Shop) -> None:
        self.execute = shop.execute


def test_responder_acts_the_same_when_it_can_only_execute() -> None:
    """It holds the shop as its actuator, so prove that it never looks inside."""

    def story(hide: bool) -> str:
        shop = Shop(ShopSettings(seed=11))
        actuator: Actuator = ExecuteOnly(shop) if hide else shop
        responder = Responder(actuator)
        for tick in range(170):
            if tick == 90:
                shop.inject("bad_config", "cart", 0.8)
            responder.observe(shop.step())
        assert responder.incidents[-1].attempts
        return repr(responder.incidents)

    assert story(hide=True) == story(hide=False)
