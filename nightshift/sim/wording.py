"""Log wording. Two styles, so the held-out split never repeats the phrases used in tuning.

Keys describe what the process would notice about itself, not which fault was injected.
Several lines are deliberately vague or shared by different faults, as real logs are.
"""

from __future__ import annotations

from typing import Literal

from nightshift.contracts import Level

Style = Literal["a", "b"]

#: key -> (level, chance per tick of being written, style a phrases, style b phrases)
Template = tuple[Level, float, tuple[str, ...], tuple[str, ...]]

CONDITION_LOGS: dict[str, Template] = {
    "memory_leak": (
        "WARN",
        0.45,
        ("GC pause {n} ms, heap {pct}% after collection", "heap usage {pct}% and rising"),
        ("full collection freed little, old generation at {pct}%", "allocation stalled {n} ms"),
    ),
    "slow_query": (
        "WARN",
        0.6,
        (
            "slow query {n} ms: SELECT * FROM products WHERE lower(name) LIKE $1",
            "sequential scan on products, {n} ms",
        ),
        (
            "statement took {n} ms, plan changed to full table scan",
            "duration: {n} ms  execute fetch_items: SELECT sku, price FROM products",
        ),
    ),
    "bad_deploy": (
        "ERROR",
        0.7,
        (
            "unhandled exception in handler: KeyError 'variant_id'",
            "TypeError: unsupported operand in price calculation",
        ),
        ("panic recovered: nil pointer in request handler", "500 returned: field 'sku' missing"),
    ),
    "slow_deploy": (
        "WARN",
        0.35,
        ("request took {n} ms in handler", "handler exceeded latency budget ({n} ms)"),
        ("slow handler: {n} ms before first byte", "render step used {n} ms"),
    ),
    "bad_config": (
        "ERROR",
        0.6,
        ("invalid value for setting 'max_items': using none", "feature flag 'pricing_v2' unknown"),
        ("could not parse setting 'currency'", "required option missing, request aborted"),
    ),
    "disk_full": (
        "ERROR",
        0.7,
        ("write failed: no space left on device", "could not extend file: disk is full"),
        ("ENOSPC while appending to journal", "volume has 0 bytes free, write rejected"),
    ),
    "cache_stampede": (
        "WARN",
        0.5,
        ("{n} keys expired in the same second", "many concurrent rebuilds of the same key"),
        ("mass expiry: {n} entries dropped together", "duplicate recompute for hot key"),
    ),
    "cache_eviction": (
        "WARN",
        0.6,
        ("evicted {n} keys, memory limit reached", "maxmemory reached, evicting"),
        ("out of room: {n} live entries removed", "LRU pressure high, dropping live keys"),
    ),
    "retry_storm": (
        "WARN",
        0.6,
        ("retrying request, attempt 6 of 12", "retry budget exceeded, still retrying"),
        ("attempt 7 failed, trying again without backoff", "resending call immediately (try 5)"),
    ),
    "connection_leak": (
        "ERROR",
        0.6,
        (
            "timed out waiting for a database connection from pool",
            "pool exhausted: 20 of 20 in use",
        ),
        ("no free connection after {n} ms", "all pooled connections are checked out"),
    ),
    "noisy_neighbour": (
        "WARN",
        0.25,
        ("CPU throttled for {n} ms", "scheduler delay {n} ms"),
        ("steal time high on host", "run queue long, waiting for CPU"),
    ),
    "traffic_flood": (
        "WARN",
        0.6,
        (
            "{n} requests from one address range in 10 s",
            "unusual user agent volume: python-requests",
        ),
        ("same client fingerprint seen {n} times", "burst of requests without a session cookie"),
    ),
    "provider_outage": (
        "ERROR",
        0.7,
        ("card-provider returned 503", "card-provider: upstream not available"),
        ("charge request to card-provider failed (HTTP 502)", "card-provider gave no answer"),
    ),
    "lock_contention": (
        "WARN",
        0.6,
        ("process {n} still waiting for ShareLock on transaction", "deadlock detected, retrying"),
        ("row lock held for {n} ms by idle session", "transaction blocked by another session"),
    ),
    "crash_loop": (
        "ERROR",
        0.6,
        ("process exited with code 139, restarting", "liveness probe failed, container restarted"),
        ("instance died on start (signal 11)", "back-off before next start"),
    ),
    "thread_deadlock": (
        "WARN",
        0.4,
        ("worker has not reported progress for {n} s", "thread pool has no idle workers"),
        ("watchdog: {n} workers stuck", "request queued, every worker is occupied"),
    ),
    "dns_failure": (
        "ERROR",
        0.7,
        ("lookup failed: temporary failure in name resolution", "getaddrinfo: name not known"),
        ("could not resolve host for upstream", "resolver returned SERVFAIL"),
    ),
    "key_mismatch": (
        "ERROR",
        0.7,
        ("token signature invalid: unknown key id", "JWT verification failed"),
        ("rejecting token, kid not in key set", "signature check did not pass"),
    ),
    "clock_skew": (
        "ERROR",
        0.6,
        ("timestamp is in the future",),
        ("request timestamp outside allowed window", "event is newer than current time"),
    ),
    "descriptor_exhaustion": (
        "ERROR",
        0.6,
        ("accept failed: too many open files",),
        ("EMFILE when opening socket", "cannot open file: descriptor limit"),
    ),
    "slow_storage": (
        "WARN",
        0.6,
        ("write to volume finished after {n} ms",),
        ("fsync needed {n} ms", "I/O wait {n} ms on data volume"),
    ),
    "connection_quota": (
        "ERROR",
        0.6,
        ("connection limit reached, turning client away",),
        ("listener at capacity, new sessions refused", "quota of open sessions used up"),
    ),
}

#: Written by the *caller* of a broken component. {peer} is the callee.
CALLER_LOGS: dict[str, Template] = {
    "timeout": (
        "WARN",
        0.45,
        ("call to {peer} timed out after {n} ms",),
        ("gave up waiting for {peer} ({n} ms)",),
    ),
    "error": ("WARN", 0.35, ("{peer} returned 500",), ("bad response from {peer}: 5xx",)),
    "unreachable": (
        "ERROR",
        0.35,
        ("connection to {peer} failed",),
        ("could not connect to {peer}",),
    ),
    "tls": (
        "ERROR",
        0.5,
        ("TLS handshake with {peer} failed: certificate has expired",),
        ("x509: {peer} certificate is past its notAfter date",),
    ),
    "loss": (
        "WARN",
        0.3,
        ("connection to {peer} reset, retransmitting",),
        ("lost packets on route to {peer}",),
    ),
}

#: Always present, on healthy services too. Many of them name problems that are not there.
BACKGROUND: tuple[tuple[Level, tuple[str, ...], tuple[str, ...]], ...] = (
    ("INFO", ("request completed in {n} ms",), ("served in {n} ms",)),
    ("INFO", ("health check ok",), ("probe passed",)),
    ("WARN", ("GC pause 41 ms, heap 62% after collection",), ("allocation stalled 12 ms",)),
    ("WARN", ("retrying request, attempt 1 of 2",), ("attempt 1 failed, trying again",)),
    ("WARN", ("certificate expires in 21 days",), ("certificate renewal due in 3 weeks",)),
    ("WARN", ("disk usage at 71%",), ("volume is 70% used",)),
    ("WARN", ("request took 410 ms in handler",), ("slow handler: 395 ms before first byte",)),
    ("ERROR", ("client closed connection early",), ("broken pipe while writing response",)),
)

DATABASE_BACKGROUND: tuple[tuple[Level, tuple[str, ...], tuple[str, ...]], ...] = (
    ("WARN", ("slow query 320 ms: nightly statistics",), ("statement took 300 ms, vacuum",)),
    ("INFO", ("checkpoint complete",), ("checkpoint finished",)),
)

#: What a service logs when it is failing but has no idea why.
VAGUE_LOG: Template = (
    "WARN",
    0.35,
    ("request failed: internal error", "operation did not complete in time"),
    ("something went wrong while handling request", "upstream or local failure, giving up"),
)

#: Scary subjects that healthy services sometimes go on about.
HERRING_TOPICS: tuple[str, ...] = (
    "memory_leak",
    "slow_deploy",
    "retry_storm",
    "noisy_neighbour",
    "bad_deploy",
    "connection_leak",
    "lock_contention",
    "cache_eviction",
)
