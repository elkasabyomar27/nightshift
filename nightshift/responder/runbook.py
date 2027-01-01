"""The runbook: what each known cause is called, where it can occur and how it is fixed.

This is operator knowledge. It says nothing about what is wrong right now.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from nightshift.contracts import EDGES, SERVICES, link

Risk = Literal["low", "high"]

APPS = ("gateway", "auth", "catalog", "cart", "orders", "payments")
LINKS = tuple(link(a, b) for a, b in EDGES)


@dataclass(frozen=True, slots=True)
class Action:
    name: str
    label: str
    risk: Risk
    why: str


@dataclass(frozen=True, slots=True)
class Cause:
    name: str
    title: str
    where: tuple[str, ...]
    action: str
    follow_up: str
    #: Telling clues. Without at least one of them on the component, a person must agree first.
    #: Failing or slow alone proves nothing: every fault does that, including ones not listed here.
    proof: tuple[str, ...]


ACTIONS: dict[str, Action] = {
    a.name: a
    for a in (
        Action("restart_service", "Restart", "low", "Rolling restart; capacity dips briefly"),
        Action(
            "rollback_deploy",
            "Roll back the last release of",
            "low",
            "Returns to a version that worked",
        ),
        Action(
            "revert_config",
            "Revert the last settings change on",
            "low",
            "Returns to settings that worked",
        ),
        Action(
            "renew_certificate",
            "Renew the certificate of",
            "low",
            "Adds a new certificate, removes nothing",
        ),
        Action("free_disk_space", "Delete rotated logs on", "low", "Deletes only rotated logs"),
        Action("warm_cache", "Warm up", "low", "Refills keys in a controlled way"),
        Action("raise_cache_memory", "Raise the memory limit of", "low", "Uses spare memory"),
        Action("reroute_link", "Reroute traffic on", "low", "Moves traffic to the standby path"),
        Action("enable_circuit_breaker", "Enable the circuit breaker on", "low", "Stops repeated calls"),
        Action("recycle_connections", "Recycle database connections of", "low", "Reopens the pool"),
        Action(
            "replace_instances",
            "Replace the instances of",
            "low",
            "Starts fresh instances on other hosts",
        ),
        Action("flush_dns", "Flush the DNS cache of", "low", "Forces fresh lookups"),
        Action("kill_slow_query", "Stop the slow query on", "low", "Cancels one read-only query"),
        Action("sync_signing_keys", "Resync signing keys on", "low", "Loads the published key set"),
        Action("rate_limit", "Rate-limit traffic at", "high", "May turn away real customers"),
        Action(
            "switch_provider",
            "Switch to the backup card provider for",
            "high",
            "Moves real payments to another company",
        ),
        Action(
            "kill_blocking_transaction",
            "Kill the blocking transaction on",
            "high",
            "Loses the work in that transaction",
        ),
    )
}

CAUSES: dict[str, Cause] = {
    c.name: c
    for c in (
        Cause("memory_leak", "Memory leak", APPS, "restart_service", "Find the leak with a heap profile; a restart only buys time.", ("memory_growth", "log_memory")),
        Cause("slow_query", "Slow database query", ("database",), "kill_slow_query", "Add the missing index and a statement timeout.", ("log_slow_sql",)),
        Cause("bad_deploy", "Bad deploy (errors)", APPS, "rollback_deploy", "Add a test for the failing request before releasing again.", ("recent_deploy", "recent_unlisted_deploy")),
        Cause("slow_deploy", "Bad deploy (slow)", APPS, "rollback_deploy", "Add a latency check to the release pipeline.", ("recent_deploy", "recent_unlisted_deploy")),
        Cause("bad_config", "Bad configuration", APPS, "revert_config", "Validate settings before they are applied.", ("recent_config", "recent_unlisted_config", "log_config")),
        Cause("expired_certificate", "Expired certificate", SERVICES, "renew_certificate", "Automate renewal and alert 14 days ahead.", ("log_tls",)),
        Cause("disk_full", "Full disk", ("orders", "payments", "database"), "free_disk_space", "Alert on disk growth and shorten log retention.", ("disk_growth", "log_disk")),
        Cause("cache_stampede", "Cache stampede", ("cache",), "warm_cache", "Spread key expiry times and allow one rebuild per key.", ("hit_ratio_drop",)),
        Cause("cache_eviction", "Cache out of memory", ("cache",), "raise_cache_memory", "Review key sizes and set a memory budget.", ("memory_growth", "log_eviction")),
        Cause("network_delay", "Network delay", LINKS, "reroute_link", "Ask the network team to check the slow path.", ("slow_wire",)),
        Cause("packet_loss", "Packet loss", LINKS, "reroute_link", "Ask the network team to check the lossy path.", ("lost_calls", "log_loss")),
        Cause("retry_storm", "Retry storm", APPS, "enable_circuit_breaker", "Add backoff, jitter and a retry budget.", ("extra_calls",)),
        Cause("connection_leak", "Connection pool exhausted", APPS, "recycle_connections", "Find the code path that does not return connections.", ("pool_full", "log_pool")),
        Cause("noisy_neighbour", "Noisy neighbour", (*APPS, "database"), "replace_instances", "Reserve CPU for this service.", ("log_cpu", "cpu_high")),
        Cause("traffic_flood", "Bot traffic flood", ("gateway",), "rate_limit", "Add bot filtering in front of the gateway.", ("load_up",)),
        Cause("provider_outage", "Card provider outage", ("payments",), "switch_provider", "Test automatic failover between providers.", ("provider_fails",)),
        Cause("lock_contention", "Database lock contention", ("database",), "kill_blocking_transaction", "Shorten transactions and set a lock timeout.", ("log_locks",)),
        Cause("crash_loop", "Crash loop", APPS, "replace_instances", "Read the crash dump before the evidence is gone.", ("restarts",)),
        Cause("thread_deadlock", "Deadlocked workers", APPS, "restart_service", "Take a thread dump next time, before restarting.", ("cpu_idle", "log_stuck")),
        Cause("dns_failure", "DNS failure", APPS, "flush_dns", "Monitor the resolver and add a second one.", ("cannot_reach_all", "log_dns")),
        Cause("key_mismatch", "Signing key mismatch", ("auth",), "sync_signing_keys", "Publish new keys before they are used.", ("recent_key_rotation", "recent_unlisted_key", "log_token")),
    )
}  # fmt: skip

#: A service runs something that nobody wrote down. Good changes get forgotten too.
UNLISTED = frozenset({"recent_unlisted_deploy", "recent_unlisted_config", "recent_unlisted_key"})

#: All clues that say what happened to a service, not what is wrong with it.
CHANGES = UNLISTED | {"recent_deploy", "recent_config", "recent_key_rotation"}

UNKNOWN = "unknown"


def title(cause: str) -> str:
    return "Unknown cause" if cause == UNKNOWN else CAUSES[cause].title


def candidates() -> list[tuple[str, str]]:
    """Every (component, cause) pair worth considering, including "I do not know"."""
    known = [(where, c.name) for c in CAUSES.values() for where in c.where]
    return known + [(service, UNKNOWN) for service in SERVICES]


def describe(action: str, target: str) -> str:
    return f"{ACTIONS[action].label} {target}"
