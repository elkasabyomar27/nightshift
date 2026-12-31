"""Online anomaly detection. Uses only samples up to the current tick.

Each metric is compared with its own recent past using the median and the median absolute
deviation, so one odd sample neither raises an alert nor spoils the baseline. A change must
be statistically unusual, large enough to matter, and persistent.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from nightshift.contracts import SERVICES
from nightshift.responder.history import METRICS, Array, History
from nightshift.responder.model import Alert

MIN_BASELINE = 20
NEEDED = 3  # abnormal samples ...
OUT_OF = 4  # ... out of this many
TREND_TICKS = 12
FORECAST_TICKS = 180  # half an hour
REFILL_RISE = 0.03  # the hit ratio has clearly turned upwards
REFILL_PATIENCE = 8  # samples a refilling cache gets before it counts as an incident
UNEXPLAINED_LOAD = 1.8  # growth in calls relative to growth in customers


@dataclass(frozen=True, slots=True)
class Rule:
    direction: int  # +1 alerts on increases, -1 on decreases
    z: float
    min_change: float  # in the metric's own unit
    min_ratio: float  # relative to the baseline; 1 means "no requirement"
    symptom: bool
    floor: float  # smallest noise level we assume, so flat series are not over-sensitive


RULES: dict[str, Rule] = {
    "error_rate": Rule(+1, 5.0, 0.025, 1.0, True, 0.003),
    "latency_p50": Rule(+1, 5.0, 0.0, 1.45, True, 0.2),
    "latency_p95": Rule(+1, 5.0, 0.0, 1.6, True, 0.5),
    "hit_ratio": Rule(-1, 5.0, 0.12, 1.0, True, 0.01),
    "pool_used": Rule(+1, 5.0, 0.40, 1.0, True, 0.02),
    "cpu": Rule(+1, 5.0, 0.20, 1.0, False, 0.02),
    "workers_busy": Rule(+1, 5.0, 0.30, 1.0, False, 0.02),
    "rps": Rule(+1, 5.0, 0.0, 1.45, False, 1.0),
}

#: The front door sees every customer, so a smaller error rate there already matters.
GATEWAY_MIN_ERROR = 0.012


@dataclass(frozen=True, slots=True)
class Baseline:
    median: Array  # (service, metric)
    spread: Array


class Detector:
    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], list[bool]] = {}
        self._since: dict[tuple[str, str], int] = {}
        self._last: dict[tuple[str, str], tuple[float, float]] = {}
        self._low_since: int | None = None

    def update(self, history: History) -> tuple[list[Alert], Baseline | None]:
        """Alerts active right now, and the baseline they were judged against."""
        normal = history.baseline()
        if normal.shape[2] < MIN_BASELINE:
            return [], None
        baseline = robust_baseline(normal)
        latest = history.recent(1)[:, :, 0]
        smooth = median_last_axis(history.recent(4))  # survives a missing sample
        alerts: list[Alert] = []
        for i, service in enumerate(SERVICES):
            for metric, rule in RULES.items():
                j = METRICS.index(metric)
                median, value = float(baseline.median[i, j]), float(latest[i, j])
                if np.isnan(median):
                    continue
                spread = max(float(baseline.spread[i, j]), rule.floor, 0.03 * abs(median))
                score = rule.direction * (value - median) / spread
                abnormal = _abnormal(service, metric, rule, value, median, score)
                alert = self._track(history.tick, service, metric, abnormal, value, median, score)
                if alert:
                    alerts.append(alert)
            alerts.extend(self._volume_alerts(history, baseline, i, service))
        alerts = [self._unexplained_load(a, smooth, baseline) for a in alerts]
        if self._refilling(history, baseline):
            alerts = [replace(a, symptom=False) if _follows_refill(a) else a for a in alerts]
        return alerts, baseline

    def _refilling(self, history: History, baseline: Baseline) -> bool:
        """True while a cache that lost some keys is visibly filling up again by itself.

        A broken cache keeps falling or stays down. One that recovers gets a little time, and
        customers who notice (errors, slow pages) still raise an incident at once.
        """
        usual = float(baseline.median[SERVICES.index("cache"), METRICS.index("hit_ratio")])
        recent = history.series("cache", "hit_ratio", 6)
        seen = recent[np.isfinite(recent)]
        if len(seen) == 0 or usual - seen[-1] < REFILL_RISE:
            self._low_since = None
            return False
        if self._low_since is None:
            self._low_since = history.tick
        if history.tick - self._low_since > REFILL_PATIENCE:
            return False
        return bool(seen[-1] - seen.min() >= REFILL_RISE)

    def _unexplained_load(self, alert: Alert, smooth: Array, baseline: Baseline) -> Alert:
        """More load is normal if customers cause it, and a symptom if they do not."""
        if alert.metric != "rps" or alert.service in ("gateway", "cache"):
            return alert
        front, rps = SERVICES.index("gateway"), METRICS.index("rps")
        usual = baseline.median[:, rps]
        customers = float(smooth[front, rps]) / max(1.0, float(usual[front]))
        i = SERVICES.index(alert.service)
        here = float(smooth[i, rps]) / max(1.0, float(usual[i]))
        # Comparisons with a missing value are False, so no data means no symptom.
        unexplained = customers > 0 and here / max(0.5, customers) > UNEXPLAINED_LOAD
        return replace(alert, symptom=True) if unexplained else alert

    def _track(
        self,
        tick: int,
        service: str,
        metric: str,
        abnormal: bool | None,
        value: float,
        median: float,
        score: float,
    ) -> Alert | None:
        key = (service, metric)
        hits = self._hits.setdefault(key, [])
        if abnormal is not None:  # a missing sample neither confirms nor clears
            hits.append(abnormal)
            del hits[:-OUT_OF]
        if sum(hits) < NEEDED:
            self._since.pop(key, None)
            return None
        since = self._since.setdefault(key, tick - NEEDED + 1)
        if abnormal is None:  # no sample this tick; keep showing the last one
            value, score = self._last.get(key, (median, RULES[metric].z))
        self._last[key] = (value, score)
        return Alert(service, metric, since, value, median, score, RULES[metric].symptom)

    def _volume_alerts(self, history: History, baseline: Baseline, i: int, service: str) -> list[Alert]:
        """Memory and disk fill slowly, so watch where they are heading. Also restarts."""
        found: list[Alert] = []
        for metric in ("memory", "disk"):
            recent = history.series(service, metric, TREND_TICKS)
            median = float(baseline.median[i, METRICS.index(metric)])
            last = _median(recent[-3:])
            level = median if np.isnan(last) else last
            rise = level - median
            if not rise > 0.07:
                self._since.pop((service, metric), None)
                continue
            slope = trend(recent)
            soon = slope > 0 and (1 - level) / slope < FORECAST_TICKS
            bad = soon or (rise > 0.15 and level > 0.85)
            key = (service, metric)
            if bad:
                since = self._since.setdefault(key, history.tick)
                found.append(Alert(service, metric, since, level, median, rise / 0.02, True))
            else:
                self._since.pop(key, None)
        restarts = history.series(service, "restarts", TREND_TICKS)
        seen = restarts[np.isfinite(restarts)]
        extra = float(seen[-1] - seen[0]) if len(seen) else 0.0
        if extra >= 1:
            since = self._since.setdefault((service, "restarts"), history.tick)
            found.append(Alert(service, "restarts", since, extra, 0.0, 6.0 * extra, True))
        else:
            self._since.pop((service, "restarts"), None)
        return found


def _abnormal(
    service: str, metric: str, rule: Rule, value: float, median: float, score: float
) -> bool | None:
    if np.isnan(value):
        return None
    needed = rule.min_change
    if service == "gateway" and metric == "error_rate":
        needed = GATEWAY_MIN_ERROR
    change = rule.direction * (value - median)
    big_enough = change >= needed and (rule.min_ratio == 1.0 or value >= rule.min_ratio * median)
    return bool(score >= rule.z and big_enough)


def robust_baseline(normal: Array) -> Baseline:
    median = median_last_axis(normal)
    spread = 1.4826 * median_last_axis(np.abs(normal - median[:, :, None]))
    return Baseline(median, spread)


def median_last_axis(values: Array) -> Array:
    """Median that skips missing samples; NaN where a metric does not exist.

    Same result as ``np.nanmedian``, which is far slower on many short rows.
    """
    ordered = np.sort(values, axis=-1)  # NaN sorts last
    count = np.isfinite(ordered).sum(axis=-1)
    low, high = np.maximum(count - 1, 0) // 2, np.minimum(count // 2, values.shape[-1] - 1)
    pair = np.take_along_axis(ordered, np.stack([low, high], axis=-1), axis=-1)
    result: Array = np.where(count > 0, pair.mean(axis=-1), np.nan)
    return result


def _follows_refill(alert: Alert) -> bool:
    """Fewer hits, and more database reads, are what a refilling cache looks like."""
    return (alert.service, alert.metric) in {("cache", "hit_ratio"), ("database", "rps")}


def _median(values: Array) -> float:
    """``median_last_axis`` for one short row, without the array overhead."""
    seen = sorted(v for v in values.tolist() if v == v)
    if not seen:
        return float("nan")
    return float((seen[(len(seen) - 1) // 2] + seen[len(seen) // 2]) / 2)


def trend(values: Array) -> float:
    """Slope between the middles of the older and newer half, robust to single bad samples."""
    clean = values[np.isfinite(values)]
    if len(clean) < 6:
        return 0.0
    half = len(clean) // 2
    older, newer = np.sort(clean[:half]), np.sort(clean[half:])
    return float((newer[len(newer) // 2] - older[len(older) // 2]) / (len(clean) - half))
