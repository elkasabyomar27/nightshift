# Plan

Nightshift is an AIOps incident responder for a **simulated** online shop. Someone
breaks the shop; Nightshift notices, finds the cause, fixes it if that is safe, checks
recovery and writes the report. No paid service, and no AI key needed.

This file was written before the code. The scoring rules below were fixed before the
responder existed, so they could not be bent to suit it.

## Three packages, one hard boundary

| Package | Knows the injected fault? | Job |
|---|---|---|
| `nightshift/sim` | yes | the shop, its faults, its telemetry, the effect of fixes |
| `nightshift/responder` | **no** | detect, group, rank, fix, verify, report |
| `nightshift/evaluation` | yes | runs both, compares the responder with the truth |

`responder` and `sim` share only `nightshift/contracts.py` (metrics, logs, spans, change
events, the dependency graph, action requests). The actuator answers "executed" or
"rejected", never "that was right". Tests enforce the import rule and check that no
fault name appears in anything the responder can read.

## Simulator

- Ten simulated seconds per tick. Eight services: gateway, auth, catalog, cart, orders,
  payments, database, cache.
- **Causal, not painted.** Faults change state (capacity, memory, query cost, link delay,
  certificate validity, retry policy). Load then flows down the graph; latency and errors
  flow back up. Fixes change the same state, so a wrong fix really does not work.
- Traffic follows a daily curve. Noise, scrape gaps, dropped logs, sampled traces,
  misleading background warnings and harmless deploys are always present.
- Separate random streams per component, so a fault does not reshuffle the noise.

## Responder

1. Detect: rolling robust baselines, persistence, trend checks for slow leaks.
2. Group: related alerts become one incident.
3. Rank: every (component, cause) pair scored on metrics, logs, traces, changes and the graph.
4. Fix: a runbook maps the cause to an action. A safety gate in the actuator, not in the
   UI, decides whether it may run alone or needs approval.
5. Verify: watch for recovery. If it does not come, rule that cause out and re-rank.
   After three attempts, hand over to a human.
6. Report: every claim points to its evidence.

## Optional AI layer

One `Investigator` interface, with a built-in and a model-backed version. The model gets
read-only tools and can write an opinion and the report. It has no path to the actuator.
Everything on screen says which one produced it.

## Scoring rules (fixed now)

- **Cause** = (component, kind). Report exact match and component-only match, top 1 and top 3.
- **A missed incident counts as wrong** in the headline number. Accuracy given detection is
  shown next to it.
- **Double faults:** top 1 is right if either true cause is first. Separately: how often
  both are in the top 3, and how often both were fixed.
- **Link faults** sit on an edge (caller->callee). For component-only scoring either end counts.
- **Time to detect:** simulated seconds from injection to incident opened; median and p90.
- **False alarms:** incidents opened with no fault active, per simulated day, and the share
  of harmless scenarios that raised one.
- **Fix worked:** judged from simulator truth (faults cleared and users served normally), not
  from the responder's own verdict. Also: first attempt vs eventually, unattended vs with
  approval, and false "recovered" claims. The evaluation simulates an approver who always
  says yes; that is stated wherever the number appears.
- 95% intervals on headline rates, plus a table per fault kind.

## Held-out protocol

- Tuning uses the dev split only. Held-out differs in seeds, severity, onset, time of day,
  traffic level, ramp speed, target service, log wording and telemetry loss.
- Two fault kinds exist only in held-out and the responder has no signature for them. They
  are scored separately: did it find the right service, and did it admit it did not know?
- The responder is committed first. The run records that commit, and every held-out run is
  appended to `results/heldout_ledger.jsonl`. If logic changes afterwards, a fresh seed range is
  used and the README says so.
- Baselines: fixed thresholds (tuned on dev) for detection; loudest service, deepest alerting
  service, and Nightshift without graph / logs / traces for ranking.

## Order of work

1. Contracts, topology, simulator, three faults, and a thin responder through the whole loop
2. All faults and harmless scenarios
3. Full responder and safety rules
4. AI layer and the injection test
5. Evaluation: tune on dev, freeze, run held-out once
6. Dashboard, checked in a real browser at laptop and phone size
7. README with the real numbers
