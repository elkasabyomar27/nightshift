"""Turns the true state of the shop into the imperfect picture that monitoring collects."""

from __future__ import annotations

import math
import zlib
from typing import TYPE_CHECKING

import numpy as np

from nightshift.contracts import (
    DEPENDENCIES,
    EXTERNAL,
    SERVICES,
    ChangeEvent,
    LogLine,
    Observation,
    Span,
    SpanStatus,
)
from nightshift.sim.shop import CALLS
from nightshift.sim.wording import (
    BACKGROUND,
    CALLER_LOGS,
    CONDITION_LOGS,
    DATABASE_BACKGROUND,
    HERRING_TOPICS,
    VAGUE_LOG,
    Template,
)

if TYPE_CHECKING:
    from nightshift.sim.engine import Shop, ShopSettings

TRACES_PER_TICK = 6


class TelemetryWriter:
    def __init__(self, settings: ShopSettings) -> None:
        self._settings = settings
        self._metric_rng = {name: self._stream(f"metrics/{name}") for name in SERVICES}
        self._log_rng = self._stream("logs")
        self._signal_rng = self._stream("signal-logs")
        self._trace_rng = self._stream("traces")
        self._drift: dict[tuple[str, str], float] = {}
        self._log_count = 0
        self._trace_count = 0
        self._planted: list[tuple[str, str]] = []
        self._herring_rng = self._stream("red-herrings")
        self._herring: tuple[str, str, int] | None = None  # service, topic, last tick
        self._silent: set[tuple[str, str]] = set()

    def _stream(self, name: str) -> np.random.Generator:
        entropy = [self._settings.seed, zlib.crc32(name.encode())]
        return np.random.default_rng(np.random.SeedSequence(entropy))

    def plant(self, service: str, message: str) -> None:
        self._planted.append((service, message))

    def decide_telltale(self, kind: str, component: str) -> None:
        """Many faults never log a useful line. Decide once, when the fault begins."""
        if self._signal_rng.random() >= self._settings.telltale:
            self._silent.add((component, kind))

    def observe(self, shop: Shop, changes: tuple[ChangeEvent, ...]) -> Observation:
        metrics = {name: self._metrics(shop, name) for name in SERVICES}
        return Observation(shop.tick, metrics, self._logs(shop), self._spans(shop), changes)

    # --- metrics ------------------------------------------------------------------------

    def _metrics(self, shop: Shop, name: str) -> dict[str, float]:
        state, rng, noise = shop.services[name], self._metric_rng[name], self._settings.noise
        true: dict[str, tuple[float, float]] = {  # value, relative noise
            "rps": (state.rps * (1 - state.refused), 0.03),
            "latency_p50": (state.latency_ms * 0.82, 0.05),
            "latency_p95": (state.latency_ms * 1.9, 0.09),
            "cpu": (state.cpu, 0.06),
            "memory": (state.memory, 0.012),
            "disk": (state.disk, 0.002),
            "workers_busy": (state.busy, 0.10),
        }
        if name not in ("gateway", "cache"):
            true["pool_used"] = (state.pool, 0.08)
        if name == "cache":
            true["hit_ratio"] = (shop.hit_ratio, 0.012)
        out: dict[str, float] = {}
        for metric, (value, spread) in true.items():
            step, lost, spike = rng.normal(), rng.random(), rng.random()
            drift = 0.6 * self._drift.get((name, metric), 0.0) + step
            self._drift[name, metric] = drift
            measured = value * math.exp(drift * 0.8 * spread * noise)
            if metric.startswith("latency") and spike < 0.004:
                measured *= 2.5  # a single slow scrape window
            if metric in ("cpu", "memory", "disk", "workers_busy", "pool_used", "hit_ratio"):
                measured = min(1.0, measured)
            if lost >= self._settings.scrape_loss:
                out[metric] = measured
        # Errors are counted, so small services have naturally jumpy error rates.
        requests = max(1.0, state.rps * 10)
        failures = rng.normal(state.error * requests, math.sqrt(requests * max(state.error, 1e-4)))
        if rng.random() >= self._settings.scrape_loss:
            out["error_rate"] = min(1.0, max(0.0, failures / requests))
        out["restarts"] = float(state.restarts)
        return out

    # --- logs ---------------------------------------------------------------------------

    def _logs(self, shop: Shop) -> tuple[LogLine, ...]:
        lines: list[LogLine] = []
        self._background(shop.tick, lines)
        self._red_herrings(shop.tick, lines)
        self._from_conditions(shop, lines)
        self._from_callers(shop, lines)
        for service, message in self._planted:
            self._log_count += 1
            lines.append(LogLine(f"L{self._log_count:05d}", shop.tick, service, "WARN", message))
        self._planted.clear()
        return tuple(lines)

    def _background(self, tick: int, lines: list[LogLine]) -> None:
        for service in SERVICES:
            roll, pick, size = self._log_rng.random(3)
            if roll > 0.22:
                continue
            pool = BACKGROUND + (DATABASE_BACKGROUND * 2 if service == "database" else ())
            level, style_a, style_b = pool[int(pick * len(pool))]
            phrases = style_a if self._settings.log_style == "a" else style_b
            self._emit(lines, tick, service, level, phrases[0], size, "")

    def _red_herrings(self, tick: int, lines: list[LogLine]) -> None:
        """A healthy service complains loudly for a while about something that is not wrong."""
        start, pick, where, length = self._herring_rng.random(4)
        if self._herring is None and start < self._settings.red_herrings:
            topic = HERRING_TOPICS[int(pick * len(HERRING_TOPICS))]
            service = SERVICES[int(where * len(SERVICES))]
            self._herring = (service, topic, tick + 3 + int(length * 15))
        if self._herring:
            service, topic, last = self._herring
            self._maybe(lines, tick, service, CONDITION_LOGS[topic])
            if tick >= last:
                self._herring = None

    def _from_conditions(self, shop: Shop, lines: list[LogLine]) -> None:
        for component, kind in shop.active_faults:
            if component not in SERVICES or kind not in CONDITION_LOGS:
                continue
            state = shop.services[component]
            quiet = (kind == "memory_leak" and state.memory < 0.72) or (
                kind == "disk_full" and state.disk < 0.97
            )
            if quiet:
                continue
            silent = (component, kind) in self._silent
            template = VAGUE_LOG if silent else CONDITION_LOGS[kind]
            self._maybe(lines, shop.tick, component, template)

    def _from_callers(self, shop: Shop, lines: list[LogLine]) -> None:
        for (caller, callee), edge in shop.links.items():
            peer = shop.services[callee]
            wire = f"{caller}->{callee}"
            checks: list[tuple[str, float]] = [
                ("timeout", edge.timeout),
                ("error", peer.error),
                ("unreachable", edge.unreachable),
                ("tls", self._loud(shop, callee, "expired_certificate")),
                ("loss", self._loud(shop, wire, "packet_loss")),
            ]
            for key, strength in checks:
                if strength > 0.04:
                    self._maybe(lines, shop.tick, caller, CALLER_LOGS[key], callee, strength)

    def _loud(self, shop: Shop, component: str, kind: str) -> float:
        fault = (component, kind)
        return 1.0 if fault in shop.active_faults and fault not in self._silent else 0.0

    def _maybe(
        self,
        lines: list[LogLine],
        tick: int,
        service: str,
        template: Template,
        peer: str = "",
        strength: float = 1.0,
    ) -> None:
        level, chance, style_a, style_b = template
        roll, pick, size = self._signal_rng.random(3)
        if roll < chance * min(1.0, 0.4 + strength):
            phrases = style_a if self._settings.log_style == "a" else style_b
            self._emit(lines, tick, service, level, phrases[int(pick * len(phrases))], size, peer)

    def _emit(
        self,
        lines: list[LogLine],
        tick: int,
        service: str,
        level: str,
        phrase: str,
        size: float,
        peer: str,
    ) -> None:
        lost = self._signal_rng.random() < self._settings.log_loss
        if lost or service in self._settings.quiet_logs:
            return
        self._log_count += 1
        message = phrase.format(n=int(40 + size * 900), pct=int(80 + size * 18), peer=peer)
        line_id = f"L{self._log_count:05d}"
        lines.append(LogLine(line_id, tick, service, level, message))  # type: ignore[arg-type]

    # --- traces -------------------------------------------------------------------------

    def _spans(self, shop: Shop) -> tuple[Span, ...]:
        spans: list[Span] = []
        for _ in range(TRACES_PER_TICK):
            self._trace_count += 1
            trace_id = f"T{self._trace_count:05d}"
            self._walk(shop, spans, trace_id, None, "client", "gateway")
        return tuple(spans)

    def _walk(
        self,
        shop: Shop,
        spans: list[Span],
        trace_id: str,
        parent: int | None,
        caller: str,
        name: str,
    ) -> tuple[float, bool]:
        """Record one call and everything beneath it. Returns client time and success."""
        rng, state = self._trace_rng, shop.services[name]
        edge = shop.links.get((caller, name))
        span_id = len(spans)
        if edge and rng.random() < edge.unreachable:
            waited = float(15 * rng.lognormal(0, 0.4))
            status: SpanStatus = "unreachable"
            spans.append(Span(trace_id, span_id, parent, shop.tick, caller, name, waited, 0.0, status))
            return waited, False
        spans.append(Span(trace_id, span_id, parent, shop.tick, caller, name, 0, 0, "ok"))
        server = float(state.self_ms * rng.lognormal(0, 0.3))
        ok = bool(rng.random() >= state.own_error)
        if ok:
            for callee in DEPENDENCIES[name]:
                spec = CALLS[name, callee]
                # Checkouts are rare but valuable, so tracing samples them more often.
                share = 0.22 if (name, callee) == ("gateway", "orders") else spec.per_request
                if rng.random() < min(1.0, share):
                    child_ms, child_ok = self._walk(shop, spans, trace_id, span_id, name, callee)
                    server += child_ms
                    ok = ok and (child_ok or rng.random() > spec.critical)
            if name == "payments":
                child_ms, child_ok = self._external(shop, spans, trace_id, span_id)
                server, ok = server + child_ms, ok and child_ok
        client = server + (float(edge.delay_ms * rng.lognormal(0, 0.2)) if edge else 0.0)
        status = "ok" if ok else "error"
        if edge and client > CALLS[caller, name].timeout_ms:
            client, status, ok = CALLS[caller, name].timeout_ms, "timeout", False
        spans[span_id] = Span(trace_id, span_id, parent, shop.tick, caller, name, client, server, status)
        return client, ok

    def _external(self, shop: Shop, spans: list[Span], trace_id: str, parent: int) -> tuple[float, bool]:
        took = float(shop.provider_ms * self._trace_rng.lognormal(0, 0.25))
        ok = bool(self._trace_rng.random() >= shop.provider_error)
        spans.append(
            Span(
                trace_id,
                len(spans),
                parent,
                shop.tick,
                "payments",
                EXTERNAL,
                took,
                took,
                "ok" if ok else "error",
            )
        )
        return took, ok
