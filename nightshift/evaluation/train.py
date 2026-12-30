"""Learns the evidence weights from labelled practice incidents.

Uses the train split for the weights and further practice runs, with other seeds, for the
temperature. Never touches held-out scenarios.
"""

from __future__ import annotations

import math

from nightshift.evaluation.parallel import run_all
from nightshift.evaluation.scenarios import Scenario, build
from nightshift.evaluation.simulate import HORIZON_TICKS
from nightshift.responder.agent import Responder
from nightshift.responder.evidence import CaseEvidence
from nightshift.responder.rank import Example, Ranker, Signatures, learn
from nightshift.sim.engine import Shop

TEMPERATURE_SEED = 1_500_000


def gather(scenario: Scenario) -> tuple[CaseEvidence, list[tuple[str, str]]] | None:
    """The evidence available at the first diagnosis, with the true cause as its label."""
    shop = Shop(scenario.settings)
    responder = Responder(shop, ranker=Ranker(Signatures({}, 1.0)))
    for tick in range(scenario.onset + HORIZON_TICKS):
        if tick == scenario.onset:
            for fault in scenario.faults:
                shop.inject(fault.kind, fault.component, fault.severity, fault.ramp)
        responder.observe(shop.step())
        if responder.last_case is not None:
            return (responder.last_case, scenario.truth) if tick > scenario.onset else None
    return None


def train() -> Signatures:
    first = [x for x in run_all(gather, build("train")) if x]
    second = [x for x in run_all(gather, build("train", TEMPERATURE_SEED)[::2]) if x]
    examples: list[Example] = [(case.levels, truth) for case, truth in first]
    weights = learn(examples)
    scored = [_scores(weights, case, truth[0]) for case, truth in second]
    temperature = min((0.5 + 0.25 * i for i in range(39)), key=lambda t: _log_loss(scored, t))
    signatures = Signatures(weights, temperature)
    signatures.save(
        incidents=len(examples), calibration_incidents=len(second), split="train", log_style="a"
    )
    return signatures


def _scores(
    weights: dict[str, dict[str, list[float]]], case: CaseEvidence, truth: tuple[str, str]
) -> tuple[list[float], float | None]:
    """All scores for one case, and the score of the true cause."""
    scored = Ranker(Signatures(weights, 1.0)).score_all(case)
    return [s.score for s in scored], next((s.score for s in scored if s.key == truth), None)


def _log_loss(cases: list[tuple[list[float], float | None]], temperature: float) -> float:
    loss = 0.0
    for scores, true_score in cases:
        best = max(scores)
        total = sum(math.exp((s - best) / temperature) for s in scores)
        right = 0.0 if true_score is None else math.exp((true_score - best) / temperature) / total
        loss -= math.log(max(right, 1e-3))
    return loss


if __name__ == "__main__":
    result = train()
    print(f"learned {len(result.weights)} signatures, temperature {result.temperature}")
