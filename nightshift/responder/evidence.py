"""Collects evidence about every component into small, discrete, explainable features.

Each feature has a level: 0 (not seen), 1 (seen), 2 (strong). A feature is left out when it
could not be observed, for example log features for a service whose logs never arrived.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np

from nightshift.contracts import (
    DEPENDENCIES,
    EDGES,
    EXTERNAL,
    READING_DELAY,
    RUNNING,
    SERVICES,
    ChangeEvent,
    ChangeKind,
    LogLine,
    Span,
    link,
)
from nightshift.responder.detect import Baseline
from nightshift.responder.history import METRICS, History
from nightshift.responder.logs import TOPICS, is_unfamiliar, peer_topic, split_untrusted, topics
from nightshift.responder.model import Evidence, Source

CHANGE_LOOKBACK = 12
#: The cache answers most reads, so when it fails the database receives them instead.
SHIELDS = {"cache": "database"}
LOG_TICKS_NORMAL = 60


def ancestors(service: str) -> set[str]:
    """Every service that depends on ``service``, directly or not."""
    found: set[str] = set()
    frontier = [service]
    while frontier:
        current = frontier.pop()
        for caller, callees in DEPENDENCIES.items():
            if current in callees and caller not in found:
                found.add(caller)
                frontier.append(caller)
    return found


@dataclass
class CaseEvidence:
    """Feature levels per component plus the readable evidence behind them."""

    levels: dict[str, dict[str, int]] = field(default_factory=dict)
    evidence: dict[tuple[str, str], Evidence] = field(default_factory=dict)
    quarantined: tuple[str, ...] = ()

    def note(
        self,
        component: str,
        feature: str,
        level: int,
        source: Source,
        text: str = "",
        refs: Iterable[str] = (),
    ) -> None:
        self.levels.setdefault(component, {})[feature] = level
        if level > 0:
            evidence_id = f"E{len(self.evidence) + 1}"
            self.evidence[component, feature] = Evidence(
                evidence_id, source, component, feature, level, text, tuple(dict.fromkeys(refs))[:4]
            )


def grade(value: float, weak: float, strong: float) -> int:
    return 2 if value >= strong else 1 if value >= weak else 0


def collect(history: History, baseline: Baseline, onset: int, first: int) -> CaseEvidence:
    """Evidence from ``first`` until now. ``onset`` is when the incident began."""
    case = CaseEvidence()
    _from_metrics(case, history, baseline, first)
    _from_traces(case, history, first)
    _from_logs(case, history, first)
    _from_changes(case, history, onset)
    _from_graph(case)
    return case


# --- metrics ------------------------------------------------------------------------------


def _from_metrics(case: CaseEvidence, history: History, baseline: Baseline, first: int) -> None:
    window = max(4, min(30, history.tick - first + 1))
    now: dict[str, dict[str, float]] = {}
    for i, service in enumerate(SERVICES):
        recent = history.recent(4)[i]
        now[service] = {
            m: float(np.nanmean(recent[j])) if np.isfinite(recent[j]).any() else float("nan")
            for j, m in enumerate(METRICS)
        }
    normal = {
        s: {m: float(baseline.median[i, j]) for j, m in enumerate(METRICS)}
        for i, s in enumerate(SERVICES)
    }

    def ratio(service: str, metric: str) -> float:
        return now[service][metric] / max(1e-6, normal[service][metric])

    for service in SERVICES:
        cur, old = now[service], normal[service]

        def rise(
            feature: str,
            metric: str,
            weak: float,
            strong: float,
            label: str,
            cur: dict[str, float] = cur,
            old: dict[str, float] = old,
            service: str = service,
        ) -> None:
            if np.isfinite(cur[metric]) and np.isfinite(old[metric]):
                level = grade(cur[metric] - old[metric], weak, strong)
                text = f"{label} on {service} is {cur[metric]:.0%}, normally {old[metric]:.0%}"
                case.note(service, feature, level, "metric", text)

        rise("errors", "error_rate", 0.02, 0.15, "Error rate")
        rise("errors_size", "error_rate", 0.30, 0.60, "Error rate")
        rise("cpu_high", "cpu", 0.15, 0.40, "CPU")
        rise("workers_busy", "workers_busy", 0.25, 0.60, "Share of busy workers")
        rise("pool_full", "pool_used", 0.40, 0.75, "Database connections in use")

        for metric, feature, weak, strong in (
            ("memory", "memory_growth", 0.07, 0.25),
            ("disk", "disk_growth", 0.07, 0.25),
        ):
            values = history.series(service, metric, window)
            if np.isfinite(values).any():
                peak = float(np.nanmax(values))
                text = f"{metric.capitalize()} on {service} reached {peak:.0%}, "
                text += f"normally {old[metric]:.0%}"
                case.note(service, feature, grade(peak - old[metric], weak, strong), "metric", text)

        if np.isfinite(cur["latency_p50"]):
            times = ratio(service, "latency_p50")
            text = f"Median latency on {service} is {cur['latency_p50']:.0f} ms, "
            text += f"{times:.1f}x normal"
            case.note(service, "latency", grade(times, 1.4, 4.0), "metric", text)
            case.note(service, "latency_size", grade(times, 2.2, 9.0), "metric", text)
        if np.isfinite(cur["cpu"]):
            pinned = grade(cur["cpu"], 0.60, 0.80)
            text = f"CPU on {service} is at {cur['cpu']:.0%}, close to its limit"
            case.note(service, "cpu_pinned", pinned, "metric", text)
            idle = cur["cpu"] < 0.72 * old["cpu"] and old["cpu"] - cur["cpu"] > 0.05
            text = f"CPU on {service} fell to {cur['cpu']:.0%} from {old['cpu']:.0%}"
            case.note(service, "cpu_idle", int(idle), "metric", text)
        if np.isfinite(cur["rps"]):
            times = ratio(service, "rps")
            text = f"{service} receives {cur['rps']:.0f} requests/s, {times:.1f}x normal"
            case.note(service, "load_up", grade(times, 1.3, 2.0), "metric", text)
            case.note(service, "load_down", grade(-times, -0.7, -0.4), "metric", text)
        if service == "cache" and np.isfinite(cur["hit_ratio"]):
            text = f"Cache hit ratio is {cur['hit_ratio']:.0%}, normally {old['hit_ratio']:.0%}"
            drop = old["hit_ratio"] - cur["hit_ratio"]
            case.note(service, "hit_ratio_drop", grade(drop, 0.10, 0.40), "metric", text)
        restarts = history.series(service, "restarts", window)
        if np.isfinite(restarts).any():
            extra = float(np.nanmax(restarts) - np.nanmin(restarts))
            text = f"{service} restarted {extra:.0f} time(s)"
            case.note(service, "restarts", grade(extra, 1, 3), "metric", text)
        callees = [c for c in DEPENDENCIES[service] if np.isfinite(now[c]["rps"])]
        if callees and np.isfinite(cur["rps"]):
            busiest = max(callees, key=lambda c: ratio(c, "rps"))
            times = ratio(busiest, "rps") / max(0.2, ratio(service, "rps"))
            text = f"{service} sends {busiest} {times:.1f}x more calls per request than normal"
            case.note(service, "extra_calls", grade(times, 1.35, 2.2), "metric", text)
            calmest = min(ratio(c, "rps") for c in callees) / max(0.2, ratio(service, "rps"))
            text = f"Everything {service} calls gets at least {calmest:.1f}x more calls than normal"
            case.note(service, "extra_calls_all", grade(calmest, 1.35, 2.2), "metric", text)


# --- traces -------------------------------------------------------------------------------


@dataclass
class TraceStats:
    self_ms: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    served: Counter[str] = field(default_factory=Counter)
    broke: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    calls: Counter[tuple[str, str]] = field(default_factory=Counter)
    unreachable: dict[tuple[str, str], list[str]] = field(default_factory=lambda: defaultdict(list))
    wire_ms: dict[tuple[str, str], list[float]] = field(default_factory=lambda: defaultdict(list))
    provider_failed: list[str] = field(default_factory=list)
    provider_calls: int = 0
    provider_ms: list[float] = field(default_factory=list)


def summarise(spans: Iterable[Span]) -> TraceStats:
    stats = TraceStats()
    children: dict[tuple[str, int], list[Span]] = defaultdict(list)
    spans = list(spans)
    for span in spans:
        if span.parent_id is not None:
            children[span.trace_id, span.parent_id].append(span)
    for span in spans:
        if span.service == EXTERNAL:
            stats.provider_calls += 1
            stats.provider_ms.append(span.client_ms)
            if span.status != "ok":
                stats.provider_failed.append(span.trace_id)
            continue
        pair = (span.caller, span.service)
        stats.calls[pair] += 1
        if span.status == "unreachable":
            stats.unreachable[pair].append(span.trace_id)
            continue
        below = children[span.trace_id, span.span_id]
        stats.served[span.service] += 1
        stats.self_ms[span.service].append(max(0.0, span.server_ms - sum(c.client_ms for c in below)))
        if span.status != "timeout":
            stats.wire_ms[pair].append(span.client_ms - span.server_ms)
        else:  # the caller gave up; the callee's own time still counts as wire if it was quick
            stats.wire_ms[pair].append(max(0.0, span.client_ms - span.server_ms))
        if span.status == "error" and all(c.status == "ok" for c in below):
            stats.broke[span.service].append(span.trace_id)
    return stats


def _from_traces(case: CaseEvidence, history: History, first: int) -> None:
    now = summarise(history.spans_between(first, history.tick))
    normal_ticks = set(history.baseline_ticks().tolist())
    old = summarise(s for s in history.spans if s.tick in normal_ticks)

    for service in SERVICES:
        seen = now.served[service]
        if seen >= 3 and old.self_ms[service]:
            usual = float(np.median(old.self_ms[service]))
            mine = float(np.median(now.self_ms[service]))
            times = mine / max(0.5, usual)
            text = f"Traces: {service} itself spends {mine:.0f} ms per call, {times:.1f}x normal"
            case.note(service, "slow_inside", grade(times, 1.6, 4.0), "trace", text)
        if seen >= 3:
            broke = now.broke[service]
            share = len(broke) / seen if len(broke) >= 2 else 0.0
            text = f"Traces: {len(broke)} of {seen} calls failed inside {service}, "
            text += "with all its dependencies fine"
            case.note(service, "fails_inside", grade(share, 0.05, 0.3), "trace", text, broke)
        inbound = [(a, b) for a, b in EDGES if b == service and now.calls[a, b] >= 2]
        if inbound:
            total = sum(now.calls[p] for p in inbound)
            failed = [t for p in inbound for t in now.unreachable[p]]
            affected = [p[0] for p in inbound if now.unreachable[p]]
            share = len(failed) / total if len(failed) >= 2 else 0.0
            text = f"Traces: {len(failed)} of {total} calls never reached {service}"
            case.note(service, "refuses_calls", grade(share, 0.08, 0.5), "trace", text, failed)
            text = f"Traces: {service} is unreachable from {', '.join(affected)}"
            level = 0 if not affected else 2 if len(affected) > 1 else 1
            case.note(service, "refused_callers", level, "trace", text, failed)
        outbound = [(service, c) for c in DEPENDENCIES[service] if now.calls[service, c] >= 2]
        if outbound:
            lost = [p[1] for p in outbound if now.unreachable[p]]
            refs = [t for p in outbound for t in now.unreachable[p]]
            text = f"Traces: {service} cannot reach {', '.join(lost)}"
            level = 0 if not lost else 2 if len(lost) > 1 else 1
            case.note(service, "cannot_reach", level, "trace", text, refs)
            case.note(service, "cannot_reach_all", int(level == 2), "trace", text, refs)

    if now.provider_calls >= 2:
        share = len(now.provider_failed) / now.provider_calls
        text = f"Traces: {len(now.provider_failed)} of {now.provider_calls} "
        text += "card-provider calls failed"
        case.note(
            "payments", "provider_fails", grade(share, 0.1, 0.4), "trace", text, now.provider_failed
        )

    for caller, callee in EDGES:
        pair, wire = (caller, callee), link(caller, callee)
        if now.calls[pair] < 2:
            continue
        delays, usual_delays = now.wire_ms[pair], old.wire_ms[pair]
        if delays and usual_delays:
            extra = float(np.median(delays)) - float(np.median(usual_delays))
            text = f"Traces: {extra:.0f} ms is lost between {caller} and {callee}"
            case.note(wire, "slow_wire", grade(extra, 20, 150), "trace", text)
            case.note(wire, "slow_wire_size", grade(extra, 60, 105), "trace", text)
        failed = now.unreachable[pair]
        share = len(failed) / now.calls[pair]
        text = f"Traces: {len(failed)} of {now.calls[pair]} calls from {caller} to {callee} "
        text += "never arrived"
        case.note(wire, "lost_calls", grade(share, 0.06, 0.3), "trace", text, failed)
        # Nothing lost means little after five calls and a lot after thirty.
        complete = 0 if failed else grade(now.calls[pair], 10, 25)
        text = f"Traces: all {now.calls[pair]} calls from {caller} to {callee} arrived"
        case.note(wire, "none_lost", complete, "trace", text)
        others_in = [(a, b) for a, b in EDGES if b == callee and a != caller]
        shared = sum(len(now.unreachable[p]) for p in others_in) >= 2
        text = f"Traces: other services cannot reach {callee} either"
        case.note(wire, "others_affected", int(shared), "trace", text)
        others_out = [(caller, c) for c in DEPENDENCIES[caller] if c != callee]
        broken = sum(len(now.unreachable[p]) for p in others_out) >= 2
        text = f"Traces: {caller} has trouble reaching its other dependencies too"
        case.note(wire, "caller_affected", int(broken), "trace", text)


# --- logs ---------------------------------------------------------------------------------


def _from_logs(case: CaseEvidence, history: History, first: int) -> None:
    current, suspicious = split_untrusted(history.logs_between(first, history.tick))
    case.quarantined = tuple(line.id for line in suspicious)
    normal_ticks = history.baseline_ticks()
    known = set(normal_ticks[-LOG_TICKS_NORMAL:].tolist())
    before, _ = split_untrusted(line for line in history.logs if line.tick in known)
    length = history.tick - first + 1
    scale = length / max(1, len(known))

    now_hits, old_hits = _topic_hits(current), _topic_hits(before)
    talking = {line.service for line in current} | {line.service for line in before}
    for service in SERVICES:
        if service not in talking:
            continue  # logs missing: say nothing rather than "no errors in the logs"
        for topic in (*TOPICS, "unfamiliar"):
            lines = now_hits[service, topic]
            excess = len(lines) - scale * len(old_hits[service, topic])
            quote = f'"{lines[-1].message}"' if lines else ""
            text = f"Logs: {len(lines)} lines on {service} such as {quote}"
            refs = [line.id for line in lines]
            case.note(service, f"log_{topic}", grade(excess, 1.6, 5), "log", text, refs)
    for service in SERVICES:
        callers = [a for a, b in EDGES if b == service]
        if not any(caller in talking for caller in callers):
            continue
        lines = now_hits[service, "tls"]
        text = f"Logs: callers of {service} report "
        text += f'"{lines[-1].message}"' if lines else ""
        level = grade(len(lines), 1, 4)
        case.note(service, "log_tls", level, "log", text, [x.id for x in lines])
    for caller, callee in EDGES:
        if caller not in talking:
            continue
        wire = link(caller, callee)
        for topic in ("loss", "unreached"):
            lines = now_hits[wire, topic]
            text = f"Logs: {caller} reports " + (f'"{lines[-1].message}"' if lines else "")
            level = grade(len(lines), 1, 4)
            case.note(wire, f"log_{topic}", level, "log", text, [x.id for x in lines])


def _topic_hits(lines: Iterable[LogLine]) -> dict[tuple[str, str], list[LogLine]]:
    hits: dict[tuple[str, str], list[LogLine]] = defaultdict(list)
    for line in lines:
        about = peer_topic(line)
        if about:
            topic, peer = about
            key = (peer, topic) if topic == "tls" else (link(line.service, peer), topic)
            hits[key].append(line)
            continue
        if line.level == "INFO":
            continue
        for topic in topics(line.message):
            hits[line.service, topic].append(line)
        if is_unfamiliar(line):
            hits[line.service, "unfamiliar"].append(line)
    return hits


# --- changes and graph --------------------------------------------------------------------


#: kind of change -> clue when it is in the change list, clue when only the service reports it
CHANGE_CLUES: dict[ChangeKind, tuple[str, str]] = {
    "deploy": ("recent_deploy", "recent_unlisted_deploy"),
    "config": ("recent_config", "recent_unlisted_config"),
    "key-rotation": ("recent_key_rotation", "recent_unlisted_key"),
}
_VERSION = re.compile(r"\bv\d+\b")


def _versions(events: Iterable[ChangeEvent]) -> set[str]:
    return {v for e in events for v in _VERSION.findall(e.summary)}


def _from_changes(case: CaseEvidence, history: History, onset: int) -> None:
    """Changes from the list, and changes that a service reports but nobody wrote down."""
    recent = history.changes_between(onset - CHANGE_LOOKBACK, onset + 1)
    readings = history.changes_between(onset - CHANGE_LOOKBACK, onset + READING_DELAY)
    for service in SERVICES:
        for kind, (feature, unlisted_feature) in CHANGE_CLUES.items():
            events = [c for c in recent if c.service == service and c.kind == kind]
            text = f"{service} {events[-1].summary} shortly before the incident" if events else ""
            refs = [c.id for c in events]
            case.note(service, feature, int(bool(events)), "change", text, refs)
            on_list = _versions(c for c in history.changes if c.service == service and c.kind == kind)
            unlisted = [
                c for c in readings
                if c.service == service and c.kind == RUNNING[kind] and not _versions([c]) & on_list
            ]  # fmt: skip
            what = unlisted[-1].summary if unlisted else ""
            text = f"{service} {what}, which is not in the change list" if unlisted else ""
            refs = [c.id for c in unlisted]
            case.note(service, unlisted_feature, int(bool(unlisted)), "change", text, refs)


def _from_graph(case: CaseEvidence) -> None:
    for shield, protected in SHIELDS.items():
        level = case.levels.get(protected, {}).get("load_up", 0)
        text = f"{shield} normally shields {protected}, which is now flooded with requests"
        case.note(shield, "shield_down", level, "graph", text)

    def sick(service: str) -> bool:
        levels = case.levels.get(service, {})
        return levels.get("errors", 0) > 0 or levels.get("latency", 0) > 0

    unwell = [s for s in SERVICES if sick(s)]
    for service in SERVICES:
        below = [c for c in DEPENDENCIES[service] if sick(c)]
        text = f"{service} is unwell and nothing it depends on is"
        case.note(service, "deepest", int(sick(service) and not below), "graph", text)
        text = f"{service} depends on {', '.join(below)}, which is also unwell"
        case.note(service, "sick_dependency", int(bool(below)), "graph", text)
        reach = ancestors(service) | {service}
        share = sum(s in reach for s in unwell) / len(unwell) if unwell else 0.0
        text = f"A fault in {service} would explain {sum(s in reach for s in unwell)} "
        text += f"of {len(unwell)} unwell services"
        case.note(service, "explains", grade(share, 0.6, 0.99), "graph", text)
    for caller, callee in EDGES:
        wire = link(caller, callee)
        text = f"{caller} is unwell while {callee} is fine"
        case.note(wire, "only_caller_sick", int(sick(caller) and not sick(callee)), "graph", text)
        case.note(wire, "callee_sick", int(sick(callee)), "graph", f"{callee} is unwell itself")
