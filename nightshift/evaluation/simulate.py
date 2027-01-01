"""Runs one scenario from start to finish and records what happened next to the truth."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace

from nightshift.contracts import TICK_SECONDS
from nightshift.evaluation.baselines import BLAMERS, ThresholdWatcher
from nightshift.evaluation.scenarios import Scenario
from nightshift.responder.agent import Responder
from nightshift.responder.evidence import CaseEvidence
from nightshift.responder.model import Hypothesis, Incident, Phase
from nightshift.responder.rank import SIGNATURES_PATH, Ranker, Signatures
from nightshift.sim.engine import Shop

HORIZON_TICKS = 200  # how long after the onset we keep watching
HEALTHY_ERROR = 0.02

MakeResponder = Callable[[Shop], Responder]


@dataclass
class Run:
    """Outcome of one scenario. ``truth`` was never visible to the responder."""

    scenario: str
    group: str
    truth: list[tuple[str, str]]
    harmless: str
    ticks_without_fault: int
    false_alarms: int = 0
    detected: bool = False
    detect_seconds: float | None = None
    ranking: list[tuple[str, str, float]] = field(default_factory=list)
    #: (action, target, approved by a person, removed a fault)
    actions: list[tuple[str, str, bool, bool]] = field(default_factory=list)
    first_look_seconds: float | None = None  # from the fault to the first diagnosis
    first_fix_cleared: bool = False
    all_cleared: bool = False
    healthy_at_end: bool = False
    claimed_recovery: bool = False
    false_recovery_claim: bool = False
    escalated: bool = False
    asked_approval: bool = False
    resolve_seconds: float | None = None
    settings: dict[str, float | str] = field(default_factory=dict)
    #: The same case judged by simpler methods: name -> [(component, cause)]
    alternatives: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    #: Fixed-threshold alerting: setting name -> (seconds to detect or None, false alarms)
    thresholds: dict[str, tuple[float | None, int]] = field(default_factory=dict)

    @property
    def fixed(self) -> bool:
        return self.detected and self.all_cleared and self.healthy_at_end


def run_scenario(scenario: Scenario, make: MakeResponder | None = None) -> Run:
    shop = Shop(scenario.settings)
    responder = make(shop) if make else Responder(shop, ranker=ranker_for(scenario))
    run = Run(
        scenario.id,
        scenario.group,
        scenario.truth,
        scenario.harmless,
        ticks_without_fault=scenario.onset if scenario.faults else scenario.onset + HORIZON_TICKS,
        settings=_describe(scenario),
    )
    total = scenario.onset + HORIZON_TICKS
    watcher = ThresholdWatcher()
    handled: Incident | None = None
    for tick in range(total):
        if scenario.coincidence and tick == scenario.onset - scenario.coincidence[2]:
            kind, listed, _ = scenario.coincidence
            shop.harmless_change(scenario.faults[0].component, kind, listed)
        if tick == scenario.onset:
            for fault in scenario.faults:
                shop.inject(fault.kind, fault.component, fault.severity, fault.ramp)
            if scenario.harmless:
                shop.add_harmless(scenario.harmless, scenario.harmless_ticks, scenario.harmless_size)
        broken_before = set(shop.active_faults)
        incidents_before, claims_before = len(responder.incidents), _claims(responder)
        actions_before = _action_count(responder)
        observation = shop.step()
        watcher.observe(observation)
        responder.observe(observation)

        if len(responder.incidents) > incidents_before:
            if not broken_before:
                run.false_alarms += 1
            elif not run.detected:
                run.detected = True
                run.detect_seconds = (tick - scenario.onset + 1) * TICK_SECONDS
                handled = responder.incidents[-1]
        incident = responder.current
        if incident and incident is handled and incident.diagnoses and not run.alternatives:
            run.alternatives = _alternatives(responder, incident)
            run.first_look_seconds = (tick - scenario.onset + 1) * TICK_SECONDS
        if incident and incident.phase is Phase.AWAITING_APPROVAL:
            run.asked_approval = run.asked_approval or bool(scenario.faults)
            responder.approve()  # the simulated approver always says yes
        if _action_count(responder) > actions_before and scenario.faults:
            attempt = responder.incidents[-1].attempts[-1]
            helped = set(shop.active_faults) < broken_before
            run.actions.append((attempt.action, attempt.target, attempt.approved_by_human, helped))
            if len(run.actions) == 1:
                run.first_fix_cleared = helped
        if _claims(responder) > claims_before and scenario.faults and tick >= scenario.onset:
            run.claimed_recovery = True
            if shop.active_faults:
                run.false_recovery_claim = True
            elif run.resolve_seconds is None:
                run.resolve_seconds = (tick - scenario.onset + 1) * TICK_SECONDS
    if handled is None and scenario.faults and responder.incidents:
        # An incident that was already open when the fault struck still counts as noticing it.
        last = responder.incidents[-1]
        if last.closed is None or last.closed > scenario.onset + 3:
            handled, run.detected = last, True
            run.detect_seconds = float(TICK_SECONDS)
    if handled and handled.diagnoses:
        run.ranking = [_row(h) for h in handled.diagnoses[0].hypotheses]
    for limits in watcher.grid:
        took, alarms = watcher.outcome(limits, scenario.onset, bool(scenario.faults))
        run.thresholds[limits.name] = (took * TICK_SECONDS if took else None, alarms)
    run.escalated = any(
        i.phase is Phase.ESCALATED or i.outcome == "handed over" for i in responder.incidents
    )
    run.all_cleared = not shop.active_faults
    run.healthy_at_end = shop.health.error < HEALTHY_ERROR
    return run


def ranker_for(scenario: Scenario) -> Ranker:
    """The normal ranker, or one that has never heard of the scenario's hidden cause."""
    if not scenario.hidden:
        return Ranker(_FULL)
    known = {c: w for c, w in _FULL.weights.items() if c != scenario.hidden}
    return ForgetfulRanker(replace(_FULL, weights=known), scenario.hidden)


class ForgetfulRanker(Ranker):
    """Practice at unknown faults: a cause is hidden, and so is the meaning of its log lines."""

    def __init__(self, signatures: Signatures, hidden: str) -> None:
        super().__init__(signatures)
        self._hidden = hidden

    def score_all(
        self, case: CaseEvidence, exclude: Collection[tuple[str, str]] = ()
    ) -> list[Hypothesis]:
        return super().score_all(forget_logs(case, self._hidden), exclude)


#: What a service logs about its own fault. Without the runbook entry, nobody would know.
OWN_TOPIC = {
    "memory_leak": "memory", "slow_query": "slow_sql", "bad_deploy": "exception",
    "slow_deploy": "slow_code", "bad_config": "config", "disk_full": "disk",
    "cache_stampede": "cache_expiry", "cache_eviction": "eviction", "retry_storm": "retry",
    "connection_leak": "pool", "noisy_neighbour": "cpu", "traffic_flood": "bots",
    "provider_outage": "provider", "lock_contention": "locks", "crash_loop": "crash",
    "thread_deadlock": "stuck", "dns_failure": "dns", "key_mismatch": "token",
}  # fmt: skip


def forget_logs(case: CaseEvidence, hidden: str) -> CaseEvidence:
    """The same case as someone would read it who does not know the hidden cause."""
    topic = f"log_{OWN_TOPIC.get(hidden, '')}"
    levels = {}
    for component, seen in case.levels.items():
        levels[component] = dict(seen)
        if topic in seen:
            found = levels[component].pop(topic)
            levels[component]["log_unfamiliar"] = max(found, seen.get("log_unfamiliar", 0))
        if hidden == "expired_certificate" and "log_tls" in seen:
            levels[component]["log_tls"] = 0
        if hidden == "packet_loss" and "log_loss" in seen:
            levels[component]["log_loss"] = 0
    return CaseEvidence(levels, case.evidence, case.quarantined)


ABLATIONS = ("graph", "log", "trace", "metric", "change")
_FULL = Signatures.load() if SIGNATURES_PATH.exists() else Signatures({}, 1.0)


def _alternatives(responder: Responder, incident: Incident) -> dict[str, list[tuple[str, str]]]:
    """Judge the first diagnosis again with simpler methods and with one source removed."""
    alerts = [a for a in incident.alerts.values() if a.since <= incident.diagnoses[0].tick]
    found = {name: [(s, "") for s in blame(alerts)] for name, blame in BLAMERS.items()}
    case = responder.last_case
    assert case is not None
    for source in ABLATIONS:
        ranked = Ranker(_FULL, ignore=(source,)).rank(case, 0).hypotheses
        found[f"without {source}s"] = [h.key for h in ranked[:3]]
    return found


def _row(hypothesis: Hypothesis) -> tuple[str, str, float]:
    return hypothesis.component, hypothesis.cause, round(hypothesis.confidence, 4)


def _claims(responder: Responder) -> int:
    return sum(i.outcome == "fixed" for i in responder.incidents)


def _action_count(responder: Responder) -> int:
    return sum(a.outcome != "rejected" for i in responder.incidents for a in i.attempts)


def _describe(scenario: Scenario) -> dict[str, float | str]:
    s = scenario.settings
    return {
        "severity": round(min((f.severity for f in scenario.faults), default=0.0), 2),
        "ramp": max((f.ramp for f in scenario.faults), default=0),
        "start_hour": round(s.start_hour, 1),
        "base_rps": round(s.base_rps),
        "quiet_logs": ",".join(s.quiet_logs),
    }
