"""The reflex many teams start with: restart whatever looks worst, up to three times."""

from __future__ import annotations

from nightshift.evaluation.baselines import loudest_service
from nightshift.evaluation.scenarios import Scenario
from nightshift.evaluation.simulate import HEALTHY_ERROR, HORIZON_TICKS
from nightshift.responder.agent import GATHER_TICKS, RECOVERY_LIMIT
from nightshift.responder.detect import Detector
from nightshift.responder.history import History
from nightshift.responder.safety import MAX_ATTEMPTS
from nightshift.sim.engine import Shop


def restart_loudest(scenario: Scenario) -> bool:
    """True if restarting the loudest service ended the incident."""
    shop, history, detector = Shop(scenario.settings), History(), Detector()
    noticed: int | None = None
    restarts = 0
    for tick in range(scenario.onset + HORIZON_TICKS):
        if tick == scenario.onset:
            for fault in scenario.faults:
                shop.inject(fault.kind, fault.component, fault.severity, fault.ramp)
        history.add(shop.step(), trusted=noticed is None)
        alerts, _ = detector.update(history)
        if not any(a.symptom for a in alerts):
            continue
        if noticed is None:
            noticed = tick
        due = noticed + GATHER_TICKS + restarts * RECOVERY_LIMIT
        if tick >= due and restarts < MAX_ATTEMPTS:
            shop.execute("restart_service", loudest_service(alerts)[0])
            restarts += 1
    return not shop.active_faults and shop.health.error < HEALTHY_ERROR
