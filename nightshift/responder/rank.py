"""Ranks causes by adding up evidence, in log-odds, for every (component, cause) pair.

For each feature we compare how often it appears on a component with that cause against how
often it appears on components that are merely affected. The frequencies are learned from
labelled practice incidents, then adjusted together (``evaluation/fit.py``), because clues
that restate one another must not count twice. "Unknown" competes like any other cause: it
learned from practice incidents whose true cause had been hidden.

The sum becomes a probability with a temperature, fitted on other practice incidents, so that
70% should mean right seven times in ten.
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
from nightshift.responder.runbook import CAUSES, UNKNOWN, candidates

SIGNATURES_PATH = Path(__file__).with_name("signatures.json")
KEEP = 8
KEEP_REPAIRS = 0.02  # causes less likely than this do not matter for a decision
#: A new kind of fault tends to log things we have never seen.
UNFAMILIAR_GIVEN_UNKNOWN = (0.4, 0.3, 0.3)

Odds = dict[str, list[float]]  # feature -> weight per level


@dataclass(frozen=True)
class Signatures:
    weights: dict[str, Odds]  # cause -> feature -> [weight at level 0, 1, 2]
    temperature: float
    doubt: float = 0.0  # added to "unknown", in log-odds; fitted with the temperature

    @classmethod
    def load(cls, path: Path = SIGNATURES_PATH) -> Signatures:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(data["weights"], data["temperature"], data.get("doubt", 0.0))

    def save(self, path: Path = SIGNATURES_PATH, **meta: object) -> None:
        rounded = {
            cause: {f: [round(x, 3) for x in w] for f, w in odds.items()}
            for cause, odds in self.weights.items()
        }
        data = {
            "meta": meta,
            "temperature": round(self.temperature, 3),
            "doubt": round(self.doubt, 3),
            "weights": rounded,
        }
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
    "cannot_reach_all",
    "provider_fails",
    "slow_wire",
    "slow_wire_size",
    "none_lost",
    "lost_calls",
    "others_affected",
    "caller_affected",
}


#: These say how big another feature is, so "not seen" would only confuse a reader.
SIZES = frozenset({"errors_size", "latency_size", "cpu_pinned", "slow_wire_size", "none_lost"})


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
            if (component, cause) not in exclude
            and component in case.levels
            and cause in self._signatures.weights
        ]
        return sorted(scored, key=lambda h: -h.score)

    def rank(
        self, case: CaseEvidence, tick: int, exclude: Collection[tuple[str, str]] = ()
    ) -> Diagnosis:
        scored = self.score_all(case, exclude)
        best = scored[0].score if scored else 0.0
        total = sum(math.exp(h.score - best) for h in scored)
        judged = [replace(h, confidence=math.exp(h.score - best) / total) for h in scored]
        hypotheses = tuple(h for i, h in enumerate(judged) if i < KEEP or h.confidence >= KEEP_REPAIRS)
        used = {c.evidence_id for h in hypotheses for c in h.contributions}
        used |= {
            case.evidence[h.component, f].id
            for h in hypotheses
            if h.cause in CAUSES
            for f in CAUSES[h.cause].proof
            if (h.component, f) in case.evidence
        }
        shown = tuple(e for e in case.evidence.values() if e.id in used)
        return Diagnosis(tick, hypotheses, shown, case.quarantined)

    def _score(
        self, case: CaseEvidence, component: str, cause: str
    ) -> tuple[float, float, tuple[Contribution, ...]]:
        odds = self._signatures.weights[cause]
        t = self._signatures.temperature
        reasons: list[Contribution] = []
        weights = {
            feature: odds[feature][level] / t
            for feature, level in case.levels[component].items()
            if feature in odds and source_of(feature) not in self._ignore
        }
        for feature, weight in weights.items():
            found = case.evidence.get((component, feature))
            if found:
                reasons.append(Contribution(found.id, found.text, weight))
            elif abs(weight) >= 0.4 and feature not in SIZES:
                name = feature.removeprefix("log_").replace("_", " ")
                kind = "log lines about " if feature.startswith("log_") else ""
                reasons.append(Contribution("", f"Not seen: {kind}{name} on {component}", weight))
            else:
                reasons.append(Contribution("", "", weight))
        score = sum(r.weight for r in reasons)
        if cause == UNKNOWN:
            score += self._signatures.doubt
        merged: dict[str, Contribution] = {}
        for r in reasons:  # one observation can feed two features; show it once
            first = merged.get(r.text)
            merged[r.text] = replace(first, weight=first.weight + r.weight) if first else r
        visible = sorted((r for r in merged.values() if r.text), key=lambda r: -abs(r.weight))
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
