"""Ranks causes by adding up evidence, in log-odds, for every (component, cause) pair.

For each feature we compare how often it appears on a component with that cause against how
often it appears on components that are merely affected. The frequencies are learned from
labelled practice incidents (the dev split) and stored in ``signatures.json``. The sum is
turned into a probability with a temperature, also fitted on the dev split, because the
features overlap and a plain sum would be far too sure of itself.
"""

from __future__ import annotations

import json
import math
from collections.abc import Collection
from dataclasses import dataclass, replace
from pathlib import Path

from nightshift.contracts import SERVICES
from nightshift.responder.evidence import CaseEvidence
from nightshift.responder.model import Contribution, Diagnosis, Hypothesis
from nightshift.responder.runbook import UNKNOWN, candidates

SIGNATURES_PATH = Path(__file__).with_name("signatures.json")
KEEP = 8
#: A new kind of fault tends to log things we have never seen.
UNFAMILIAR_GIVEN_UNKNOWN = (0.4, 0.3, 0.3)

Odds = dict[str, list[float]]  # feature -> weight per level


@dataclass(frozen=True)
class Signatures:
    weights: dict[str, Odds]  # cause -> feature -> [weight at level 0, 1, 2]
    temperature: float

    @classmethod
    def load(cls, path: Path = SIGNATURES_PATH) -> Signatures:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(data["weights"], data["temperature"])

    def save(self, path: Path = SIGNATURES_PATH, **meta: object) -> None:
        rounded = {
            cause: {f: [round(x, 3) for x in w] for f, w in odds.items()}
            for cause, odds in self.weights.items()
        }
        data = {"meta": meta, "temperature": round(self.temperature, 3), "weights": rounded}
        path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def source_of(feature: str) -> str:
    """Which kind of telemetry a feature comes from. Used to switch sources off in ablations."""
    if feature.startswith("log_"):
        return "log"
    if feature in GRAPH_FEATURES:
        return "graph"
    if feature in TRACE_FEATURES:
        return "trace"
    return "change" if feature.startswith("recent_") else "metric"


GRAPH_FEATURES = {
    "shield_down",
    "deepest",
    "sick_dependency",
    "explains",
    "only_caller_sick",
    "callee_sick",
}
TRACE_FEATURES = {
    "slow_inside",
    "fails_inside",
    "refuses_calls",
    "refused_callers",
    "cannot_reach",
    "provider_fails",
    "slow_wire",
    "lost_calls",
    "others_affected",
    "caller_affected",
}


#: Features that mostly restate one another. The strongest counts in full, the next half, ...
#: Without this, one slow database would be "proved" three times over.
FAMILIES: tuple[frozenset[str], ...] = (
    frozenset({"latency", "slow_inside", "workers_busy"}),
    frozenset({"errors", "fails_inside"}),
    frozenset({"refuses_calls", "refused_callers", "load_down"}),
    frozenset({"deepest", "sick_dependency", "explains"}),
    frozenset({"lost_calls", "log_loss"}),
)
REPEAT_DISCOUNT = 0.4


def discount_repeats(weights: dict[str, float]) -> dict[str, float]:
    """Shrink the weaker members of each family. Order of the input does not matter."""
    out = dict(weights)
    for family in FAMILIES:
        members = sorted((f for f in weights if f in family), key=lambda f: -abs(weights[f]))
        for position, feature in enumerate(members):
            out[feature] = weights[feature] * REPEAT_DISCOUNT**position
    return out


class Ranker:
    def __init__(self, signatures: Signatures, ignore: Collection[str] = ()) -> None:
        self._signatures = signatures
        self._ignore = frozenset(ignore)

    def score_all(
        self, case: CaseEvidence, exclude: Collection[tuple[str, str]] = ()
    ) -> list[Hypothesis]:
        """Every candidate, best first. Confidence is filled in by ``rank``."""
        scored = [
            Hypothesis(component, cause, *self._score(case, component, cause))
            for component, cause in candidates()
            if (component, cause) not in exclude and component in case.levels
        ]
        return sorted(scored, key=lambda h: -h.score)

    def rank(
        self, case: CaseEvidence, tick: int, exclude: Collection[tuple[str, str]] = ()
    ) -> Diagnosis:
        scored = self.score_all(case, exclude)
        best = scored[0].score if scored else 0.0
        t = self._signatures.temperature
        total = sum(math.exp((h.score - best) / t) for h in scored)
        hypotheses = tuple(
            replace(h, confidence=math.exp((h.score - best) / t) / total) for h in scored[:KEEP]
        )
        used = {c.evidence_id for h in hypotheses for c in h.contributions}
        shown = tuple(e for e in case.evidence.values() if e.id in used)
        return Diagnosis(tick, hypotheses, shown, case.quarantined)

    def _score(
        self, case: CaseEvidence, component: str, cause: str
    ) -> tuple[float, float, tuple[Contribution, ...]]:
        odds = self._signatures.weights.get(cause, {})
        reasons: list[Contribution] = []
        weights = {
            feature: odds[feature][level]
            for feature, level in case.levels[component].items()
            if feature in odds and source_of(feature) not in self._ignore
        }
        for feature, weight in discount_repeats(weights).items():
            found = case.evidence.get((component, feature))
            if found:
                reasons.append(Contribution(found.id, found.text, weight))
            elif abs(weight) >= 0.5:
                name = feature.removeprefix("log_").replace("_", " ")
                kind = "log lines about " if feature.startswith("log_") else ""
                reasons.append(Contribution("", f"Not seen: {kind}{name} on {component}", weight))
            else:
                reasons.append(Contribution("", "", weight))
        score = sum(r.weight for r in reasons)
        visible = sorted((r for r in reasons if r.text), key=lambda r: -abs(r.weight))
        return score, 0.0, tuple(r for r in visible if abs(r.weight) >= 0.2)[:10]


# --- learning -----------------------------------------------------------------------------

Example = tuple[dict[str, dict[str, int]], list[tuple[str, str]]]  # levels, true causes


def learn(examples: list[Example], smoothing: float = 0.5) -> dict[str, Odds]:
    """Feature frequencies per cause against bystanders, as smoothed log-odds."""
    kinds = ("service", "link")
    background: dict[str, dict[str, list[float]]] = {k: {} for k in kinds}
    per_cause: dict[str, dict[str, list[float]]] = {}
    pooled: dict[str, list[float]] = {}

    def count(table: dict[str, list[float]], levels: dict[str, int]) -> None:
        for feature, level in levels.items():
            table.setdefault(feature, [0.0, 0.0, 0.0])[level] += 1

    for all_levels, truth in examples:
        guilty = {component for component, _ in truth}
        for component, levels in all_levels.items():
            kind = "service" if component in SERVICES else "link"
            if component not in guilty:
                count(background[kind], levels)
        for component, cause in truth:
            if component in all_levels:
                count(per_cause.setdefault(cause, {}), all_levels[component])
                if component in SERVICES:
                    count(pooled, all_levels[component])

    def odds(table: dict[str, list[float]], base: dict[str, list[float]]) -> Odds:
        out: Odds = {}
        for feature, counts in table.items():
            other = base.get(feature, [0.0, 0.0, 0.0])
            p = _rates(counts, smoothing, other)
            q = _rates(other, smoothing, other)
            out[feature] = [math.log(a / b) for a, b in zip(p, q, strict=True)]
        return out

    weights = {
        cause: odds(table, background["link" if "slow_wire" in table else "service"])
        for cause, table in per_cause.items()
    }
    # "Something is wrong here, but it fits no known cause": the average fault, minus logs.
    unknown = odds(pooled, background["service"])
    unknown = {f: w for f, w in unknown.items() if source_of(f) not in ("log", "change")}
    base = _rates(background["service"].get("log_unfamiliar", [1, 0, 0]), smoothing, [1, 0, 0])
    unknown["log_unfamiliar"] = [
        math.log(a / b) for a, b in zip(UNFAMILIAR_GIVEN_UNKNOWN, base, strict=True)
    ]
    weights[UNKNOWN] = unknown
    return weights


def _rates(counts: list[float], smoothing: float, prior: list[float]) -> list[float]:
    """Level frequencies, pulled slightly towards the bystander frequencies."""
    total = sum(prior) or 1.0
    pseudo = [smoothing * (0.2 + 2.4 * p / total) for p in prior]
    whole = sum(counts) + sum(pseudo)
    return [(c + s) / whole for c, s in zip(counts, pseudo, strict=True)]
