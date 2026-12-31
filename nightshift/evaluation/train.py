"""Learns the evidence weights and their calibration from labelled practice incidents.

``learn`` gives the weights and ``calibrate``, with other seeds, turns their sum into a
probability. Neither ``tune`` nor any held-out scenario is touched here.

A coach stands in for the ranker. It knows the answer, writes down what the responder could
see each time it had to decide, and then sometimes picks a wrong cause on purpose. So the
practice includes later looks: after a right fix with a second fault left, and after a useless
one. Version 1 learned from first looks only and was lost at the second.
"""

from __future__ import annotations

import zlib
from collections.abc import Collection
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace

import numpy as np

from nightshift.contracts import SERVICES
from nightshift.evaluation.fit import Look, calibrate, fit_weights
from nightshift.evaluation.parallel import run_all
from nightshift.evaluation.scenarios import Scenario, Split, build
from nightshift.evaluation.simulate import HORIZON_TICKS, forget_logs
from nightshift.responder.agent import Responder
from nightshift.responder.evidence import CaseEvidence
from nightshift.responder.model import Diagnosis, Hypothesis, Phase
from nightshift.responder.rank import Example, Odds, Ranker, Signatures, learn
from nightshift.responder.runbook import CAUSES, UNKNOWN, candidates
from nightshift.sim.engine import Shop

WRONG_ON_PURPOSE = 0.3
#: How common unknown faults are in practice, against known ones.
UNKNOWN_SHARE = 0.5
#: For the calibration we assume one unknown fault for every five known ones.
EXPECTED_UNKNOWN = 0.2
FOLDS = 7


@dataclass
class Seen:
    case: CaseEvidence
    left: tuple[tuple[str, str], ...]
    excluded: tuple[tuple[str, str], ...]


class Coach(Ranker):
    def __init__(self, shop: Shop, seed: int) -> None:
        super().__init__(Signatures({}, 1.0))
        self._shop = shop
        self._rng = np.random.default_rng([seed, zlib.crc32(b"coach")])
        self.seen: list[Seen] = []
        self._patience = int(self._rng.integers(0, 3))  # looks to take before the first fix

    def rank(
        self, case: CaseEvidence, tick: int, exclude: Collection[tuple[str, str]] = ()
    ) -> Diagnosis:
        left = self._shop.active_faults
        if left:
            self.seen.append(Seen(case, left, tuple(exclude)))
        known = [k for k in candidates() if k[1] != UNKNOWN and k not in exclude]
        options = [k for k in left if k in known]
        if not options or self._rng.random() < WRONG_ON_PURPOSE:
            near = {c for c, _ in left} or set(SERVICES)
            wrong = [k for k in known if k not in left]
            options = [k for k in wrong if k[0] in near] or wrong
        pick = options[int(self._rng.integers(len(options)))]
        self._patience -= 1
        confidence = 0.99 if self._patience < 0 else 0.5
        return Diagnosis(tick, (Hypothesis(*pick, 9.0, confidence),), ())


def watch(scenario: Scenario) -> list[Seen]:
    """Every decision the responder faced in one practice incident."""
    shop = Shop(scenario.settings)
    coach = Coach(shop, scenario.settings.seed)
    responder = Responder(shop, ranker=coach)
    for tick in range(scenario.onset + HORIZON_TICKS):
        if tick == scenario.onset:
            for fault in scenario.faults:
                shop.inject(fault.kind, fault.component, fault.severity, fault.ramp)
        responder.observe(shop.step())
        if responder.current and responder.current.phase is Phase.AWAITING_APPROVAL:
            responder.approve()
        if tick > scenario.onset and not shop.active_faults:
            break
    return coach.seen


def looks_from(seen: list[Seen], unknown_share: float) -> list[Look]:
    """Each decision as it was, and again with its cause unknown to the responder."""
    share = 1 / max(1, len(seen))
    out = []
    for row in seen:
        out.append(Look(row.case.levels, row.left, row.excluded, "", share))
        if len(row.left) > 1:
            continue
        component, cause = row.left[0]
        ends = component.split("->")
        answers = tuple((end, UNKNOWN) for end in ends)
        levels = forget_logs(row.case, cause).levels
        excluded = tuple(k for k in row.excluded if k[1] != cause)
        out.append(Look(levels, answers, excluded, cause, share * unknown_share))
    return out


def gather(split: Split) -> list[list[Seen]]:
    return [x for x in run_all(watch, build(split)) if x]


def train() -> Signatures:
    return fit(gather("learn"), gather("calibrate"))


def fit(lessons: list[list[Seen]], checks: list[list[Seen]]) -> Signatures:
    """Weights from all kinds of fault, calibrated on kinds that each partial fit never met.

    Hiding a cause from a model that trained on it, name removed, is too easy: it still knows
    the look of it. So each fold leaves some kinds out entirely and is then shown them as
    unknown faults. That is what tells us how much doubt a new kind of fault deserves.
    """
    folds = [tuple(list(CAUSES)[i::FOLDS]) for i in range(FOLDS)]
    jobs = [((), lessons, checks), *((fold, lessons, checks) for fold in folds)]
    with ProcessPoolExecutor(4) as pool:
        (weights, _), *parts = pool.map(_fold, jobs)
    temperature, doubt, loss = calibrate([(held, w) for w, held in parts])
    signatures = Signatures(weights, temperature, doubt)
    signatures.save(
        incidents=len(lessons), looks=sum(map(len, lessons)), calibration_incidents=len(checks),
        calibration_log_loss=round(loss, 4), split="learn", log_style="a",
    )  # fmt: skip
    return signatures


Job = tuple[tuple[str, ...], list[list[Seen]], list[list[Seen]]]


def _fold(job: Job) -> tuple[dict[str, Odds], list[Look]]:
    """Weights learned without some kinds, and the looks that test them."""
    left_out, lessons, checks = job

    def met(seen: list[Seen]) -> bool:
        return any(cause in left_out for row in seen for _, cause in row.left)

    known = [seen for seen in lessons if not met(seen)]
    examples: list[Example] = [(s.case.levels, list(s.left)) for seen in known for s in seen]
    looks = [look for seen in known for look in looks_from(seen, UNKNOWN_SHARE)]
    weights = fit_weights(looks, learn(examples))
    for cause in left_out:
        weights.pop(cause, None)
    held: list[Look] = []
    for seen in checks:
        if not met(seen):
            # Every known look is judged by all folds but one, so it counts for less in each.
            rows = looks_from(seen, 0.0)
            held += [replace(x, weight=x.weight / (FOLDS - 1)) for x in rows if not x.hidden]
        else:
            held += [x for x in looks_from(seen, EXPECTED_UNKNOWN) if x.hidden in left_out and x.hidden]
    return weights, held


if __name__ == "__main__":
    result = train()
    print(f"{len(result.weights)} signatures, temperature {result.temperature:.2f}, "
          f"doubt {result.doubt:.2f}")  # fmt: skip
