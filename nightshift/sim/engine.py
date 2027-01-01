"""The shop itself: one call to ``step`` advances ten simulated seconds.

Load goes down the graph (each service calls its dependencies), then latency and errors come
back up. Faults only alter the inputs of that calculation, so cascades are emergent.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field

import numpy as np

from nightshift.contracts import (
    DEPENDENCIES,
    READING_DELAY,
    RUNNING,
    SERVICES,
    TICK_SECONDS,
    ActionResult,
    ChangeEvent,
    ChangeKind,
    Observation,
    link,
)
from nightshift.sim.faults import DISRUPTIVE, FAULTS, REPAIRS, Fault, HarmlessEvent
from nightshift.sim.shop import BASE_HIT_RATIO, CALLS, PROVIDER_MS, SPECS, TOP_DOWN
from nightshift.sim.telemetry import TelemetryWriter
from nightshift.sim.wording import Style


@dataclass(frozen=True, slots=True)
class ShopSettings:
    """Everything that varies between runs apart from the fault itself."""

    seed: int = 1
    start_hour: float = 9.0
    base_rps: float = 200.0
    noise: float = 1.0
    log_style: Style = "a"
    log_loss: float = 0.05  # chance that any log line is lost
    scrape_loss: float = 0.01  # chance that any metric sample is lost
    quiet_logs: tuple[str, ...] = ()  # services whose logs never arrive
    decoy_changes: float = 0.004  # chance per tick of a harmless change event
    telltale: float = 0.6  # chance that a fault logs anything that hints at its cause
    red_herrings: float = 0.01  # chance per tick that a healthy service logs a scary burst
    unrecorded: float = 0.15  # chance that a change was never written down
    reading_loss: float = 0.04  # chance that a service never reports what it now runs


@dataclass(slots=True)
class ServiceState:
    """What is physically true about a service right now, before measurement noise."""

    rps: float = 0.0
    error: float = 0.0
    latency_ms: float = 0.0
    self_ms: float = 0.0
    utilisation: float = 0.0
    cpu: float = 0.0
    busy: float = 0.0
    pool: float = 0.0
    memory: float = 0.0
    disk: float = 0.0
    restarts: int = 0
    refused: float = 0.0  # inbound connections that never get in
    own_error: float = 0.0


@dataclass(slots=True)
class LinkState:
    rps: float = 0.0
    delay_ms: float = 0.5
    error: float = 0.0  # as seen by the caller, before retries
    timeout: float = 0.0
    unreachable: float = 0.0


@dataclass(frozen=True, slots=True)
class Health:
    """Ground truth about customers. Used by the evaluation, never by the responder."""

    error: float
    latency_ms: float


def stream(seed: int, name: str) -> np.random.Generator:
    """An independent, stable random stream for one part of the shop."""
    return np.random.default_rng(np.random.SeedSequence([seed, zlib.crc32(name.encode())]))


def daily_demand(settings: ShopSettings, tick: int) -> float:
    """Customers per second: quiet at night, peaks after lunch and in the evening."""
    hour = (settings.start_hour + tick * TICK_SECONDS / 3600) % 24
    day = math.exp(-((hour - 13.5) ** 2) / 14) + 0.95 * math.exp(-((hour - 20) ** 2) / 7)
    return settings.base_rps * (0.4 + 0.95 * day)


@dataclass
class Shop:
    settings: ShopSettings = field(default_factory=ShopSettings)
    tick: int = 0
    services: dict[str, ServiceState] = field(init=False)
    links: dict[tuple[str, str], LinkState] = field(init=False)
    hit_ratio: float = BASE_HIT_RATIO
    provider_error: float = 0.0
    provider_ms: float = PROVIDER_MS
    _faults: list[Fault] = field(default_factory=list)
    _harmless: list[HarmlessEvent] = field(default_factory=list)
    _disrupted: dict[str, int] = field(default_factory=dict)
    _switches: set[str] = field(default_factory=set)
    _changes: list[ChangeEvent] = field(default_factory=list)
    _wobble: float = 0.0
    _version: dict[str, int] = field(default_factory=dict)
    _change_count: int = 0
    _readings: list[tuple[int, str, ChangeKind, int]] = field(default_factory=list)  # due tick first
    _reading_count: int = 0

    def __post_init__(self) -> None:
        self.services = {
            name: ServiceState(memory=spec.base_memory, disk=spec.base_disk)
            for name, spec in SPECS.items()
        }
        self.links = {pair: LinkState() for pair in CALLS}
        self._demand_rng = stream(self.settings.seed, "demand")
        self._change_rng = stream(self.settings.seed, "changes")
        self._reading_rng = stream(self.settings.seed, "readings")
        self._unlisted_rng = stream(self.settings.seed, "unlisted")
        self._telemetry = TelemetryWriter(self.settings)
        self._version = {name: int(self._change_rng.integers(40, 400)) for name in SERVICES}

    # --- things people do to the shop ---------------------------------------------------

    def inject(self, kind: str, component: str, severity: float = 0.6, ramp: int = 1) -> Fault:
        spec = FAULTS[kind]
        if component not in spec.targets:
            raise ValueError(f"{kind} cannot affect {component}")
        fault = Fault(kind, component, severity, self.tick, ramp)
        self._faults.append(fault)
        recorded = self._change_rng.random() >= self.settings.unrecorded
        if spec.change and recorded:
            self._announce(component, spec.change[0])
        elif spec.change:
            self._change_quietly(component, spec.change[0])
        self._telemetry.decide_telltale(kind, component)
        return fault

    def add_harmless(self, kind: str, duration: int, size: float) -> None:
        self._harmless.append(HarmlessEvent(kind, self.tick, duration, size))
        if kind == "harmless_deploy":
            targets = [s for s in SERVICES if s not in ("database", "cache")]
            target = targets[int(self._change_rng.integers(len(targets)))]
            self._announce(target, "deploy")
            self._disrupted[target] = self.tick + 1

    def harmless_change(self, service: str, kind: ChangeKind, listed: bool) -> None:
        """A good release or setting, written in the change list or not."""
        (self._announce if listed else self._change_quietly)(service, kind)

    def plant_log(self, service: str, message: str) -> None:
        """Write attacker-controlled text into a log, as a crafted request header would."""
        self._telemetry.plant(service, message)

    def execute(self, action: str, target: str) -> ActionResult:
        """Carry out a repair. The reply never says whether it was the right repair."""
        if action not in REPAIRS:
            return ActionResult("rejected", f"unknown action {action}")
        known = target in SERVICES or target in {link(a, b) for a, b in CALLS}
        if not known:
            return ActionResult("rejected", f"unknown target {target}")
        removed = REPAIRS[action]
        if action == "rate_limit" and ("gateway", "traffic_flood") in self.active_faults:
            self._switches.add("bots-blocked")
        self._faults = [f for f in self._faults if not (f.component == target and f.kind in removed)]
        if target in self.services:
            state = self.services[target]
            if action in ("restart_service", "replace_instances"):
                state.memory = SPECS[target].base_memory
            if action == "free_disk_space":
                state.disk = SPECS[target].base_disk
        if action in DISRUPTIVE:
            self._disrupted[target] = self.tick + 2
        if action in ("rate_limit", "switch_provider"):
            self._switches.add(action)
        return ActionResult("executed", f"{action} ran on {target}")

    # --- ground truth, for the evaluation only ------------------------------------------

    @property
    def active_faults(self) -> tuple[tuple[str, str], ...]:
        return tuple((f.component, f.kind) for f in self._faults)

    @property
    def health(self) -> Health:
        gateway = self.services["gateway"]
        return Health(gateway.error, gateway.latency_ms)

    # --- physics ------------------------------------------------------------------------

    def _size(self, kind: str, component: str) -> float:
        return sum(
            f.magnitude(self.tick) for f in self._faults if f.kind == kind and f.component == component
        )

    def _harmless_size(self, kind: str) -> float:
        return max(
            (e.size for e in self._harmless if e.kind == kind and e.active(self.tick)), default=0.0
        )

    def step(self) -> Observation:
        self._maybe_decoy_change()
        self._maybe_unlisted_change()
        self._report_readings()
        self._push_load_down()
        self._pull_results_up()
        self._fill_volumes()
        changes, self._changes = tuple(self._changes), []
        observation = self._telemetry.observe(self, changes)
        self.tick += 1
        return observation

    def _demand(self) -> float:
        self._wobble = 0.8 * self._wobble + self._demand_rng.normal(0, 0.025)
        rps = daily_demand(self.settings, self.tick) * math.exp(self._wobble * self.settings.noise)
        sale = self._harmless_size("flash_sale")
        rps *= 1.35 + 0.35 * sale if sale else 1.0
        rps = min(rps, 500.0)
        flood = self._size("traffic_flood", "gateway")
        if "rate_limit" not in self._switches:
            rps += flood
        return rps

    def _push_load_down(self) -> None:
        incoming = dict.fromkeys(SERVICES, 0.0)
        incoming["gateway"] = self._demand()
        for caller in TOP_DOWN:
            state = self.services[caller]
            state.rps = incoming[caller]
            handled = state.rps * (1 - min(0.95, state.own_error))
            extra_copies = self._size("retry_storm", caller)
            for callee in DEPENDENCIES[caller]:
                spec, edge = CALLS[caller, callee], self.links[caller, callee]
                per_request = spec.per_request
                if callee == "catalog":
                    per_request *= 1 + 0.4 * self._harmless_size("crawler")
                if callee == "database" and caller != "orders":
                    # Anything the cache cannot answer goes to the database.
                    lookups = CALLS.get((caller, "cache"))
                    if lookups:
                        broken = self.links[caller, "cache"].error
                        hit = self.hit_ratio * (1 - broken)
                        per_request += lookups.per_request * max(0.0, BASE_HIT_RATIO - hit) * 1.8
                        per_request += lookups.per_request * (1 - BASE_HIT_RATIO) * 0.5
                attempts = 1 + spec.retries * edge.error + extra_copies
                edge.rps = handled * per_request * attempts
                incoming[callee] += edge.rps * (1 - edge.unreachable)

    def _pull_results_up(self) -> None:
        self._refresh_cache()
        self._refresh_provider()
        for name in reversed(TOP_DOWN):
            self._solve(name)

    def _refresh_cache(self) -> None:
        lost = max(
            self._size("cache_stampede", "cache"),
            self._size("cache_eviction", "cache"),
            0.35 * self._harmless_size("small_cache_flush"),
        )
        target = BASE_HIT_RATIO * (1 - min(1.0, lost))
        rate = 0.8 if target < self.hit_ratio else 0.35
        self.hit_ratio += rate * (target - self.hit_ratio)

    def _refresh_provider(self) -> None:
        outage = self._size("provider_outage", "payments")
        backup = "switch_provider" in self._switches
        self.provider_error = 0.002 if backup else min(1.0, 0.002 + outage)
        self.provider_ms = PROVIDER_MS * (1.25 if backup else 1 + 4 * outage)

    def _solve(self, name: str) -> None:
        spec, state = SPECS[name], self.services[name]
        capacity, workers = spec.capacity_rps, spec.workers
        disrupted = self._disrupted.get(name, -1) >= self.tick
        if disrupted:
            capacity, workers = capacity * 0.6, workers * 0.7
        down = self._size("crash_loop", name)
        stuck = self._size("thread_deadlock", name)
        stolen = self._size("noisy_neighbour", name)
        capacity *= (1 - down) * (1 - stolen) * (1 - 0.7 * stuck)
        workers *= (1 - down) * (1 - stuck)

        slower = max(1.0, self._size("slow_deploy", name)) * (1 + 2.2 * stolen)
        if name == "database":
            slower *= max(1.0, 0.35 * self._size("slow_query", name))
            capacity /= max(1.0, 0.22 * self._size("slow_query", name))
            slower *= 1 + 0.15 * self._harmless_size("nightly_backup")
        if state.memory > 0.85:
            slower *= 1 + 9 * (state.memory - 0.85)
        slow_code = self._size("slow_deploy", name)
        if slow_code:
            capacity /= 1 + 0.06 * slow_code

        util = state.rps / max(1.0, capacity)
        congestion = 1 / (1 - min(util, 0.96) ** 3)
        shed = max(0.0, 1 - 1 / util) if util > 1 else 0.0
        self_ms = spec.base_ms * slower * congestion
        self_ms += self._size("lock_contention", name) if name == "database" else 0.0
        self_ms += 450 * stuck + self._size("slow_storage", name)
        pool_wait, pool, pool_error = self._connection_pool(name)
        self_ms += pool_wait

        wait_ms, call_error = self._wait_for_callees(name)
        if name == "payments":
            wait_ms += self.provider_ms
            call_error = 1 - (1 - call_error) * (1 - self.provider_error)

        busy = state.rps * (self_ms + wait_ms) / 1000 / max(0.5, workers)
        if busy > 0.7:
            # Requests queue for a worker; past saturation some are turned away.
            self_ms += min(1500.0, 120 * (busy - 0.7))
        saturated = max(0.0, 1 - 1 / busy) if busy > 1 else 0.0

        own = [
            spec.base_error,
            shed,
            0.8 * saturated,
            pool_error,
            self._size("bad_deploy", name),
            self._size("bad_config", name),
            self._size("key_mismatch", name),
            self._size("clock_skew", name),
            self._size("descriptor_exhaustion", name),
            0.25 * stuck,
            0.35 * down,
            min(1.0, max(0.0, (state.disk - 0.97) / 0.03)) * 0.7,
            0.02 if disrupted else 0.0,
        ]
        if "rate_limit" in self._switches and name == "gateway":
            # Blocks bots with few mistakes, but without bots it only hurts customers.
            own.append(0.008 if "bots-blocked" in self._switches else 0.12)
        if state.memory >= 1.0:
            own.append(0.35)
        blip = self._harmless_size("brief_blip")
        if blip and name == "catalog":
            own.append(0.08 * blip)
            self_ms *= 1 + 4 * blip
        state.own_error = 1 - math.prod(1 - min(0.98, e) for e in own)
        state.error = 1 - (1 - state.own_error) * (1 - call_error)
        state.self_ms = self_ms
        state.latency_ms = self_ms + wait_ms
        state.utilisation = util
        state.busy = min(1.0, busy)
        state.pool = pool
        # Failed TLS handshakes and dead instances are refused before any work is done.
        let_in = (1 - self._size("expired_certificate", name)) * (1 - 0.7 * down)
        state.refused = 1 - let_in * (1 - self._size("connection_quota", name))
        cpu = 0.07 + 0.72 * min(1.1, util) * (1 - stuck) ** 2  # stuck workers do no work
        cpu = max(cpu, 0.55 + 0.42 * stolen) if stolen else cpu
        cpu += 0.25 * self._harmless_size("nightly_backup") if name == "database" else 0.0
        cpu += 0.35 * self._harmless_size("report_job") if name == "orders" else 0.0
        cpu += 1.4 * max(0.0, state.memory - 0.85)
        state.cpu = min(1.0, cpu)
        if down:
            state.restarts += 1 if (self.tick % 3 == 0) else 0

    def _connection_pool(self, name: str) -> tuple[float, float, float]:
        """Wait time, share in use and error rate of a service's database connections."""
        if name in ("gateway", "cache"):
            return 0.0, 0.0, 0.0
        if name == "database":
            state = self.services[name]
            return 0.0, min(1.0, 0.18 + 0.7 * state.busy), 0.0
        edge, database = self.links[name, "database"], self.services["database"]
        used = min(1.0, 0.08 + edge.rps * database.latency_ms / 1000 / 12)
        leaked = self._size("connection_leak", name)
        used = max(used, leaked)
        pressure = max(0.0, used - 0.9) / 0.1
        return 420 * pressure, used, 0.35 * pressure if leaked else 0.1 * pressure

    def _wait_for_callees(self, name: str) -> tuple[float, float]:
        """Time spent waiting on calls and the chance that a failed call fails the request."""
        wait, survive = 0.0, 1.0
        no_dns = self._size("dns_failure", name)
        for callee in DEPENDENCIES[name]:
            spec, edge, peer = CALLS[name, callee], self.links[name, callee], self.services[callee]
            wire = link(name, callee)
            loss = self._size("packet_loss", wire)
            edge.delay_ms = 0.5 + self._size("network_delay", wire) + 260 * loss
            answer_ms = peer.latency_ms + edge.delay_ms
            edge.timeout = 1 / (1 + math.exp(-6 * math.log(max(answer_ms, 0.1) / spec.timeout_ms)))
            edge.timeout = edge.timeout if edge.timeout > 0.003 else 0.0
            edge.unreachable = 1 - (1 - peer.refused) * (1 - no_dns) * (1 - 0.6 * loss)
            failed = 1 - (1 - edge.unreachable) * (1 - edge.timeout) * (1 - peer.error)
            edge.error = failed
            after_retries = failed ** (1 + 0.6 * spec.retries)
            used = min(1.0, spec.per_request)
            survive *= 1 - used * spec.critical * after_retries
            reached = 1 - edge.unreachable
            one_call = min(answer_ms, spec.timeout_ms) * reached + 15 * edge.unreachable
            wait += spec.per_request * one_call * (1 + spec.retries * failed)
        return wait, 1 - survive

    def _fill_volumes(self) -> None:
        for name, state in self.services.items():
            spec = SPECS[name]
            leak = self._size("memory_leak", name)
            if state.memory >= 1.0:  # killed by the kernel, starts again from empty
                state.memory = spec.base_memory
                state.restarts += 1
                self._disrupted[name] = self.tick + 1
            elif leak:
                state.memory = min(1.0, state.memory + leak)
            if name == "cache" and self._size("cache_eviction", name):
                state.memory = min(0.995, state.memory + 0.08)
            elif name == "cache" and state.memory > spec.base_memory:
                state.memory -= 0.05
            filling = self._size("disk_full", name)
            state.disk = min(1.0, state.disk + filling) if filling else state.disk

    # --- change events ------------------------------------------------------------------

    def _announce(self, service: str, kind: ChangeKind) -> None:
        self._change_count += 1
        self._version[service] += 1
        version = f"v{self._version[service]}"
        summary = {
            "deploy": f"released {version}",
            "config": f"settings revision {version} applied",
            "key-rotation": f"signing key {version} activated",
            "job": "scheduled job started",
            "scale": "instance count adjusted",
        }[kind]
        event_id = f"C{self._change_count:03d}"
        self._changes.append(ChangeEvent(event_id, self.tick, service, kind, summary))
        self._read_later(service, kind)

    def _change_quietly(self, service: str, kind: ChangeKind) -> None:
        """The change is made, but nobody writes it down."""
        self._version[service] += 1
        self._read_later(service, kind)

    def _read_later(self, service: str, kind: ChangeKind) -> None:
        """Listed or not, the service itself tells what it runs, if the reading arrives."""
        if kind not in RUNNING:
            return
        lost, late = self._reading_rng.random(2)
        if lost >= self.settings.reading_loss:
            due = self.tick + int(late * (READING_DELAY + 1))
            self._readings.append((due, service, kind, self._version[service]))

    def _report_readings(self) -> None:
        ready = [r for r in self._readings if r[0] <= self.tick]
        self._readings = [r for r in self._readings if r[0] > self.tick]
        names = {"deploy": "release", "config": "settings revision", "key-rotation": "signing key"}
        for _, service, kind, version in ready:
            what = names[kind]
            self._reading_count += 1
            event_id, summary = f"V{self._reading_count:03d}", f"now runs {what} v{version}"
            self._changes.append(ChangeEvent(event_id, self.tick, service, RUNNING[kind], summary))

    def _maybe_decoy_change(self) -> None:
        roll, pick, which = self._change_rng.random(3)
        if roll < self.settings.decoy_changes:
            kinds: tuple[ChangeKind, ...] = ("deploy", "deploy", "config", "job", "scale")
            service = SERVICES[int(pick * len(SERVICES))]
            self._announce(service, kinds[int(which * len(kinds))])

    def _maybe_unlisted_change(self) -> None:
        """Good changes are forgotten as often as bad ones, so an unlisted one proves little."""
        roll, pick, which = self._unlisted_rng.random(3)
        forgotten = min(0.5, self.settings.unrecorded)
        if roll < self.settings.decoy_changes * 0.6 * forgotten / (1 - forgotten):
            kinds: tuple[ChangeKind, ...] = ("deploy", "deploy", "config")
            self._change_quietly(SERVICES[int(pick * len(SERVICES))], kinds[int(which * len(kinds))])
