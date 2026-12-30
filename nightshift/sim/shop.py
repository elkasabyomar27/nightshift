"""Static description of the shop: how big each service is and who calls whom, how often."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ServiceSpec:
    base_ms: float  # own work per request on an idle service
    capacity_rps: float  # requests per second at 100 % utilisation
    workers: float  # requests it can hold open at once
    base_memory: float  # fraction of the limit
    base_disk: float
    base_error: float = 0.001


SPECS: dict[str, ServiceSpec] = {
    "gateway": ServiceSpec(6, 800, 150, 0.38, 0.31),
    "auth": ServiceSpec(8, 480, 26, 0.41, 0.24),
    "catalog": ServiceSpec(14, 500, 34, 0.52, 0.35),
    "cart": ServiceSpec(9, 260, 18, 0.36, 0.22),
    "orders": ServiceSpec(22, 64, 30, 0.44, 0.41),
    "payments": ServiceSpec(30, 64, 24, 0.40, 0.37),
    "database": ServiceSpec(5, 430, 30, 0.61, 0.58),
    "cache": ServiceSpec(0.8, 2600, 80, 0.66, 0.12),
}

PROVIDER_MS = 120.0


@dataclass(frozen=True, slots=True)
class CallSpec:
    per_request: float  # calls made per request the caller handles
    timeout_ms: float
    retries: int
    critical: float  # chance that a failed call fails the caller's request


CALLS: dict[tuple[str, str], CallSpec] = {
    ("gateway", "auth"): CallSpec(0.60, 1500, 1, 1.0),
    ("gateway", "catalog"): CallSpec(0.62, 2000, 1, 1.0),
    ("gateway", "cart"): CallSpec(0.24, 2000, 1, 1.0),
    ("gateway", "orders"): CallSpec(0.06, 6000, 0, 1.0),
    ("auth", "cache"): CallSpec(1.0, 200, 0, 0.05),
    ("auth", "database"): CallSpec(0.15, 1000, 1, 0.9),
    ("catalog", "cache"): CallSpec(1.5, 200, 0, 0.05),
    ("catalog", "database"): CallSpec(0.05, 1500, 1, 0.9),
    ("cart", "cache"): CallSpec(1.0, 200, 0, 0.10),
    ("cart", "database"): CallSpec(0.30, 1200, 1, 0.9),
    ("orders", "cart"): CallSpec(1.0, 1500, 1, 1.0),
    ("orders", "payments"): CallSpec(1.0, 4000, 0, 1.0),
    ("orders", "database"): CallSpec(2.0, 1500, 1, 0.9),
    ("payments", "database"): CallSpec(1.0, 1500, 1, 0.9),
}

BASE_HIT_RATIO = 0.90

#: Callers first, so load can be pushed down in one pass and results pulled up in reverse.
TOP_DOWN: tuple[str, ...] = (
    "gateway",
    "catalog",
    "auth",
    "orders",
    "payments",
    "cart",
    "cache",
    "database",
)
