"""Adjusts the evidence weights together, so that clues which restate one another share credit.

Starts from the frequency-based log-odds of ``rank.learn`` and stays close to them. The model
is a softmax over every (component, cause) pair, "unknown" included, which is exactly how the
responder uses the weights. Fitted by plain gradient descent (Adam).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from nightshift.contracts import SERVICES
from nightshift.responder.rank import Odds
from nightshift.responder.runbook import CAUSES, LINKS, UNKNOWN, candidates

Array = NDArray[np.float64]
Key = tuple[str, str]
Clue = tuple[str, int]  # feature, level
BATCHES = 6
NEVER = -1e9


@dataclass(frozen=True)
class Look:
    """One moment at which the responder had to name a cause."""

    levels: dict[str, dict[str, int]]
    answers: tuple[Key, ...]  # any of these is right
    excluded: tuple[Key, ...] = ()
    hidden: str = ""
    weight: float = 1.0


class Problem:
    """All looks as arrays: one-hot evidence in, one score per candidate out."""

    def __init__(self, looks: Sequence[Look], features: Sequence[Clue] | None = None) -> None:
        self.keys = [k for k in candidates()]
        self.causes = [*CAUSES, UNKNOWN]
        components = [*SERVICES, *LINKS]
        seen = list(features or clues(looks))
        self.features = seen
        column = {pair: i for i, pair in enumerate(seen)}
        self.x = np.zeros((len(looks), len(components), len(seen)), dtype=np.float32)
        for n, look in enumerate(looks):
            for component, levels in look.levels.items():
                for pair in levels.items():
                    self.x[n, components.index(component), column[pair]] = 1
        # Services and links share no evidence, so each half needs only its own columns.
        self.halves = []
        for rows in (slice(0, len(SERVICES)), slice(len(SERVICES), len(components))):
            half = self.x[:, rows].reshape(-1, len(seen))
            used = np.flatnonzero(half.any(axis=0))
            self.halves.append((rows, used, half[:, used]))
        self.where = np.array([components.index(c) for c, _ in self.keys])
        self.which = np.array([self.causes.index(k) for _, k in self.keys])
        at = {key: i for i, key in enumerate(self.keys)}
        self.allowed = np.ones((len(looks), len(self.keys)), dtype=bool)
        self.right = np.zeros_like(self.allowed)
        for n, look in enumerate(looks):
            for i, (component, cause) in enumerate(self.keys):
                if cause == look.hidden or component not in look.levels:
                    self.allowed[n, i] = False
            for key in look.excluded:
                self.allowed[n, at[key]] = False
            for key in look.answers:
                self.right[n, at[key]] = self.allowed[n, at[key]]
        self.weight = np.array([x.weight for x in looks]) * self.right.any(axis=1)
        self.unknown = np.array([k == UNKNOWN for _, k in self.keys])

    def scores(self, w: Array) -> Array:
        table = np.empty((*self.x.shape[:2], w.shape[1]), dtype=np.float32)
        for rows, used, half in self.halves:  # look, component, cause
            table[:, rows] = (half @ w[used].astype(np.float32)).reshape(len(table), -1, w.shape[1])
        return np.asarray(table[:, self.where, self.which], dtype=np.float64)

    def judge(self, scores: Array) -> tuple[float, Array, Array]:
        """Mean log loss, probabilities, and the loss's slope for every score."""
        p = _softmax(np.where(self.allowed, scores, NEVER))
        q = _softmax(np.where(self.right, scores, NEVER))
        hit = np.where(self.right, p, 0).sum(axis=1)
        total = self.weight.sum()
        loss = float(-(self.weight * np.log(np.maximum(hit, 1e-12))).sum() / total)
        return loss, p, (p - q) * (self.weight / total)[:, None]

    def pull(self, slope: Array) -> Array:
        """Slope for every weight."""
        out = np.zeros((len(self.features), len(self.causes)))
        table = np.zeros((*self.x.shape[:2], len(self.causes)), dtype=np.float32)
        table[:, self.where, self.which] = slope  # every candidate has its own cell
        for rows, used, half in self.halves:
            out[used] += half.T @ table[:, rows].reshape(-1, table.shape[2])
        return out


def clues(looks: Sequence[Look]) -> list[Clue]:
    return sorted({pair for x in looks for c in x.levels.values() for pair in c.items()})


def _softmax(scores: Array) -> Array:
    shifted = np.exp(scores - scores.max(axis=1, keepdims=True))
    return np.asarray(shifted / shifted.sum(axis=1, keepdims=True))


def fit_weights(
    looks: Sequence[Look], start: dict[str, Odds], shrink: float = 0.3, hold: float = 3e-4,
    steps: int = 300,
) -> dict[str, Odds]:  # fmt: skip
    """Weights that predict the right cause best without straying far from ``start``."""
    features = clues(looks)
    order = np.random.default_rng(0).permutation(len(looks))
    batches = [Problem([looks[int(i)] for i in order[b::BATCHES]], features) for b in range(BATCHES)]
    problem = batches[0]
    anchor = np.zeros((len(problem.features), len(problem.causes)))
    legal = np.zeros_like(anchor, dtype=bool)
    for j, cause in enumerate(problem.causes):
        for i, (feature, level) in enumerate(problem.features):
            if feature in start.get(cause, {}):
                anchor[i, j] = shrink * start[cause][feature][level]
                legal[i, j] = True
    w, mean, square = anchor.copy(), np.zeros_like(anchor), np.zeros_like(anchor)
    for step in range(1, steps + 1):
        batch = batches[step % BATCHES]
        _, _, slope = batch.judge(batch.scores(w))
        g = (batch.pull(slope) + hold * (w - anchor)) * legal
        mean, square = 0.9 * mean + 0.1 * g, 0.99 * square + 0.01 * g * g
        rate = 0.05 * min(1.0, 2 * (1 - step / (steps + 1)))
        w -= rate * (mean / (1 - 0.9**step)) / (np.sqrt(square / (1 - 0.99**step)) + 1e-8)
    out: dict[str, Odds] = {}
    for j, cause in enumerate(problem.causes):
        for i, (feature, level) in enumerate(problem.features):
            if legal[i, j]:
                out.setdefault(cause, {}).setdefault(feature, [0.0, 0.0, 0.0])[level] = float(w[i, j])
    return out


def as_array(problem: Problem, weights: dict[str, Odds]) -> Array:
    w = np.zeros((len(problem.features), len(problem.causes)))
    for j, cause in enumerate(problem.causes):
        for i, (feature, level) in enumerate(problem.features):
            if feature in weights.get(cause, {}):
                w[i, j] = weights[cause][feature][level]
    return w


Judged = tuple[Sequence[Look], dict[str, Odds]]  # looks, and weights that never saw them


def calibrate(parts: Sequence[Judged]) -> tuple[float, float, float]:
    """(temperature, doubt, log loss) that make stated confidence match how often it is right."""
    problems = [Problem(looks) for looks, _ in parts]
    raws = [p.scores(as_array(p, w)) for p, (_, w) in zip(problems, parts, strict=True)]
    sizes = [float(p.weight.sum()) for p in problems]
    best = (1.0, 0.0, float("inf"))
    for temperature in np.arange(0.6, 2.41, 0.1):
        for doubt in np.arange(-2.0, 4.01, 0.25):
            losses = [
                p.judge(raw / temperature + doubt * p.unknown)[0]
                for p, raw in zip(problems, raws, strict=True)
            ]
            loss = float(np.average(losses, weights=sizes))
            if loss < best[2]:
                best = (float(temperature), float(doubt), loss)
    return best
