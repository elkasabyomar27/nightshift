"""The things that can go wrong, and what each repair actually changes.

A fault is a *condition* placed on one component. The engine turns conditions into slower
code, leaked memory, broken links and so on; symptoms are never written directly. A repair
removes specific conditions, so the wrong repair leaves the fault in place.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from nightshift.contracts import EDGES, ChangeKind, link

APPS: tuple[str, ...] = ("gateway", "auth", "catalog", "cart", "orders", "payments")
BACKENDS: tuple[str, ...] = ("auth", "catalog", "cart", "orders", "payments")
DB_CLIENTS: tuple[str, ...] = ("auth", "catalog", "cart", "orders", "payments")
LINKS: tuple[str, ...] = tuple(link(a, b) for a, b in EDGES)


@dataclass(frozen=True, slots=True)
class FaultSpec:
    kind: str
    title: str
    targets: tuple[str, ...]
    low: float  # magnitude at severity 0
    high: float  # magnitude at severity 1
    change: tuple[ChangeKind, str] | None = None  # change event that accompanies it
    novel: bool = False  # exists only in the held-out split


@dataclass(slots=True)
class Fault:
    """One injected condition. ``ramp`` is how many ticks it takes to reach full strength."""

    kind: str
    component: str
    severity: float
    start: int
    ramp: int = 1

    def magnitude(self, tick: int) -> float:
        spec = FAULTS[self.kind]
        full = spec.low + (spec.high - spec.low) * self.severity
        progress = min(1.0, (tick - self.start + 1) / max(1, self.ramp))
        return full * max(0.0, progress)


def _catalog(*specs: FaultSpec) -> dict[str, FaultSpec]:
    return {spec.kind: spec for spec in specs}


FAULTS: dict[str, FaultSpec] = _catalog(
    # magnitude: memory fraction leaked per tick
    FaultSpec("memory_leak", "Memory leak", APPS, 0.006, 0.022),
    # magnitude: how many times more expensive queries become
    FaultSpec("slow_query", "Slow database query", ("database",), 8.0, 20.0),
    # magnitude: share of requests that fail
    FaultSpec("bad_deploy", "Bad deploy (errors)", APPS, 0.12, 0.55, ("deploy", "release")),
    # magnitude: how many times slower the code becomes
    FaultSpec("slow_deploy", "Bad deploy (slow)", APPS, 4.0, 14.0, ("deploy", "release")),
    # magnitude: share of requests that fail
    FaultSpec("bad_config", "Bad configuration", APPS, 0.12, 0.6, ("config", "settings")),
    # magnitude: share of inbound connections refused
    FaultSpec("expired_certificate", "Expired certificate", (*BACKENDS, "database"), 0.6, 1.0),
    # magnitude: share of the volume filled per tick
    FaultSpec("disk_full", "Full disk", ("orders", "payments", "database"), 0.02, 0.10),
    # magnitude: share of cached keys lost
    FaultSpec("cache_stampede", "Cache stampede", ("cache",), 0.6, 1.0),
    # magnitude: share of cache memory lost
    FaultSpec("cache_eviction", "Cache out of memory", ("cache",), 0.35, 0.8),
    # magnitude: extra milliseconds on the link
    FaultSpec("network_delay", "Network delay", LINKS, 90, 600),
    # magnitude: share of packets that never arrive
    FaultSpec("packet_loss", "Packet loss", LINKS, 0.15, 0.5),
    # magnitude: extra copies of every outbound call
    FaultSpec("retry_storm", "Retry storm", ("gateway", "catalog", "auth", "orders"), 4, 12),
    # magnitude: share of database connections leaked
    FaultSpec("connection_leak", "Connection pool exhausted", DB_CLIENTS, 0.92, 1.0),
    # magnitude: share of CPU stolen
    FaultSpec("noisy_neighbour", "Noisy neighbour", (*APPS, "database"), 0.65, 0.9),
    # magnitude: extra requests per second
    FaultSpec("traffic_flood", "Bot traffic flood", ("gateway",), 650, 1300),
    # magnitude: share of provider calls that fail
    FaultSpec("provider_outage", "Card provider outage", ("payments",), 0.4, 1.0),
    # magnitude: milliseconds spent waiting on locks
    FaultSpec("lock_contention", "Database lock contention", ("database",), 60, 500),
    # magnitude: share of instances down at any moment
    FaultSpec("crash_loop", "Crash loop", APPS, 0.3, 0.75),
    # magnitude: share of workers stuck
    FaultSpec("thread_deadlock", "Deadlocked workers", APPS, 0.6, 0.95),
    # magnitude: share of outbound lookups that fail
    FaultSpec("dns_failure", "DNS failure", APPS, 0.3, 0.9),
    # magnitude: share of tokens rejected
    FaultSpec(
        "key_mismatch",
        "Signing key mismatch",
        ("auth",),
        0.25,
        0.8,
        ("key-rotation", "signing key"),
    ),
    # --- held-out only: the responder has no signature for these ---
    FaultSpec("clock_skew", "Clock skew", BACKENDS, 0.2, 0.6, novel=True),
    FaultSpec("descriptor_exhaustion", "File descriptors exhausted", APPS, 0.2, 0.6, novel=True),
    # --- added for version 2, whose author had read how the two above went wrong ---
    # magnitude: extra milliseconds per request spent waiting for the disk
    FaultSpec("slow_storage", "Slow storage", ("orders", "payments", "database"), 80, 500, novel=True),
    # magnitude: share of inbound connections turned away
    FaultSpec("connection_quota", "Connection quota reached", BACKENDS, 0.3, 0.8, novel=True),
)

KNOWN_KINDS: tuple[str, ...] = tuple(k for k, s in FAULTS.items() if not s.novel)
NOVEL_KINDS: tuple[str, ...] = tuple(k for k, s in FAULTS.items() if s.novel)

#: What each repair removes from the component it is aimed at.
REPAIRS: Mapping[str, frozenset[str]] = {
    "restart_service": frozenset(
        {"memory_leak", "thread_deadlock", "connection_leak", "descriptor_exhaustion"}
    ),
    "rollback_deploy": frozenset({"bad_deploy", "slow_deploy"}),
    "revert_config": frozenset({"bad_config"}),
    "renew_certificate": frozenset({"expired_certificate"}),
    "free_disk_space": frozenset({"disk_full"}),
    "warm_cache": frozenset({"cache_stampede"}),
    "raise_cache_memory": frozenset({"cache_eviction"}),
    "reroute_link": frozenset({"network_delay", "packet_loss"}),
    "enable_circuit_breaker": frozenset({"retry_storm"}),
    "recycle_connections": frozenset({"connection_leak"}),
    "replace_instances": frozenset(
        {"crash_loop", "noisy_neighbour", "thread_deadlock", "memory_leak", "clock_skew"}
    ),
    "rate_limit": frozenset({"traffic_flood"}),
    "switch_provider": frozenset({"provider_outage"}),
    "kill_slow_query": frozenset({"slow_query"}),
    "kill_blocking_transaction": frozenset({"lock_contention"}),
    "flush_dns": frozenset({"dns_failure"}),
    "sync_signing_keys": frozenset({"key_mismatch"}),
    # Only a person can do these: they are not in the responder's runbook.
    "move_volume": frozenset({"slow_storage"}),
    "raise_quota": frozenset({"connection_quota"}),
}

#: Repairs that take instances out of service for a moment, whether or not they help.
DISRUPTIVE: frozenset[str] = frozenset(
    {"restart_service", "rollback_deploy", "revert_config", "replace_instances"}
)


# --- Events that look alarming and are not incidents -------------------------------------

HARMLESS: dict[str, str] = {
    "quiet": "Nothing happens",
    "flash_sale": "A sale brings a burst of real customers, within capacity",
    "nightly_backup": "A backup keeps the database busy",
    "brief_blip": "One bad sample that fixes itself",
    "harmless_deploy": "A good release rolls out",
    "crawler": "A search engine crawls the catalog",
    "report_job": "A report uses spare CPU on orders",
    "small_cache_flush": "Some cached keys expire together and refill on their own",
}


@dataclass(slots=True)
class HarmlessEvent:
    kind: str
    start: int
    duration: int
    size: float  # 0..1

    def active(self, tick: int) -> bool:
        return self.start <= tick < self.start + self.duration
