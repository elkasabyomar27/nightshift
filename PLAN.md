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

# Version 2: safer, and more honest about what it does not know

Written before any version 2 tuning. The scoring rules above still hold; nothing is redefined.

## Data

| Split | Seeds from | Used for |
|---|---|---|
| `learn` | 3,000,000 | evidence weights |
| `calibrate` | 4,000,000 | turning scores into probabilities |
| `tune` | 5,000,000 | every choice of rule or limit; may be looked at as often as needed |
| `fresh` | 11,000,000 | scored **once**, after the freeze |

- Version 1's practice runs were too easy: they showed neither the bad confidence nor most of
  the failures. The new practice splits are wider (weaker faults, slower ramps, more noise and
  loss, more double faults and cache flushes). They stay inside the held-out ranges and keep the
  old log wording, so `fresh` still reaches beyond them. It is a smaller step than before.
- `fresh` uses the ranges and wording of version 1's held-out split, with more runs.
- Version 1's held-out runs are not used for tuning. Their published summary is what this work
  set out to fix, so its author has read it.

## Unknown faults

- `clock_skew` and `descriptor_exhaustion` are no longer a surprise to the author. In practice
  runs, an unknown fault is made by hiding one *known* cause from the responder.
- Two new kinds, `slow_storage` and `connection_quota`, are added to the simulator now. The
  responder is not run on them before the `fresh` run, and they are reported apart from the old two.

## Old against new

- The responder of commit `b6942b1`, with its own weights, runs on the same `fresh` scenarios,
  with the same simulator and the same scoring code. Its published scores stay in `results/v1`.
- Every measure is shown for both, including those that got worse.

## Extra measures

- On unknown faults: any useless fix, unattended **and** approved. The simulated approver always
  says yes, so asking more often improves only the first.
- On known faults: how often it asked, and how often it fixed alone. This is the price of caution.
- Confidence: Brier score, expected calibration error, and an interval for every row of the table.
- "Cannot tell delay from loss" is never counted as an exact hit.
- Time from fault to first diagnosis, because looking longer is not free.

## AI model

A fixed list of incidents on separate seeds, after the freeze, with a hard limit on requests.
Only answers the model itself gave count as AI. Compared case by case with the built-in answer.

The list is fixed in `nightshift/evaluation/ai_check.py`, on seeds from 12,000,000: six ordinary
incidents chosen by kind, and the first six where the rules put their best cause below 60%. A
second opinion matters most there, but that choice favours the model, so the two halves are
reported apart. At most 40 requests to one named model, and the first rate limit ends the test:
Google does not publish the free daily limit, and another project shares the key.

**Changed on 2026-12-31, after the freeze and the `fresh` run, before any model had answered.** The
search for unsure cases went through 80 incidents and found only two, so it now goes through 320 in
a fixed random order. `fresh-024-slow_query` was then asked once as a trial, before the counted run
of all 12. The ordinary cases, the 60% limit and the 40 requests did not change.

# Version 3: see changes that nobody wrote down

Written on 2027-01-01, after finding the cause below and before any version 3 code. The scoring
rules above still hold; nothing is redefined.

## The cause

Version 2 fixed 39 of 48 bad releases and bad settings. To find out why, the nine failed runs of
the spent `fresh` split were replayed with the hidden facts visible. All nine changes were missing
from the change list and left no useful log line. Every change that was listed or logged was
fixed. With an unknown fault put in the same place, seven of the nine gave the same evidence and
the same confidence. So no limit or weight can tell them apart. Version 1 fixed them by trying one
repair after another, and that habit ran the useless fixes on unknown faults.

## The change

- **New evidence.** Every service reports which release, settings and signing key it runs. A change
  of that which is missing from the change list is an *unlisted change*. This is a new data source.
  Versions 1 and 2 do not read it, so the gain does not come from better reasoning.
- **It must not give the answer away.** Harmless unlisted changes happen too, as often, against
  harmless listed ones, as unlisted faulty changes do. Readings arrive up to a minute late. Some
  never arrive: 4% in practice, 8% in `fresh3`.
- Shop physics, metrics, logs, traces, the change list and their random streams stay as they were.
  Versions 1 and 2 must give their recorded results again in the changed simulator.
- An unlisted change alone never lets a fix run without a person.

## Data

- `learn`, `calibrate` and `tune` as before.
- `stress` (seeds from 6,000,000) is practice. It has bad releases and settings with no log line and
  no list entry, and unknown faults that strike just after a harmless change, listed or not, on the
  same service. Unknown faults are again known causes hidden from the responder.
- `fresh3` (seeds from 13,000,000) has the ranges of `fresh`. Versions 1, 2 and 3 are scored on it
  **once**, after the freeze. All four unknown kinds are now known to the author. The responder is
  still not run on them in practice.

## Before the freeze

- On `tune` and `stress`, useless fixes on unknown faults must not rise against version 2, neither
  unasked nor approved.
- Time to first diagnosis and confidence are changed only if `tune` shows a gain that does not cost
  any of the above.

## What practice showed, written before the freeze

- The new evidence alone broke the first rule: approved useless fixes on `stress` rose from 5 to 12
  of 192. Most came from asking about a recent change while "unknown" was ahead. So when "unknown"
  on the same service fits better, a change alone, listed or not, is no longer a reason to ask. That
  brought it to 4 of 192, and 1 unasked against 2. On `tune` both stay at 0 of 126. The cost there:
  2 of 352 known faults fewer are fixed than without this rule.
- Silent, unlisted changes fixed on `stress`: 114 of 120, where version 2 fixed 36. `stress` is the
  easy case for this, as the responder was worked on while looking at it.
- Speed: two shorter waits were tried, 80 seconds instead of 120, and stopping once the ranking
  stands still. Each saved 10 seconds for the slowest tenth on `tune` and lost one silent bad
  setting on `stress`. Neither was kept.
- Confidence: retraining left the gap on known faults about the same (4.1 to 4.5 points on `tune`).
  Nothing was set by hand to improve it.
- One older test got a new setup. "It says so when it cannot tell" used a silent, unlisted bad
  setting as its example of a tie. That is the case version 3 solves, so it now uses two unlisted
  changes at once. If the service's own report is lost as well, version 3 no longer calls it a tie.
  It says "unknown", because most changes do leave a report, and hands over.
