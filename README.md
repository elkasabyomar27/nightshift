# Nightshift

An AIOps incident responder for a **simulated** online shop. You break the shop. Nightshift
notices, works out the cause from metrics, logs, traces and recent changes, applies a fix if
that is safe, checks that the shop recovered, and writes the report.

Everything here is simulated: the shop, its customers, the faults and the fixes. The scores
below say how the method does in this simulator. They do not say how it would do in a real
company.

![The control room, waiting for approval of a risky fix](docs/control-room.png)

## Run it

You need [uv](https://docs.astral.sh/uv/), which also fetches Python if necessary.

```
uv run nightshift
```

Your browser opens at http://127.0.0.1:8321. Without uv: `pip install -e .`, then
`python -m nightshift`. No key, account or paid service is needed.

Things to try:

- **Card provider outage**: the fix moves payments, so Nightshift asks you first.
- **Hide an instruction in the logs**, then break something: the planted text is set aside.
- **Clock skew**: not in the runbook. It should say so and hand over.
- **Connection quota**: also not in the runbook. If it asks to renew a certificate, say no: that
  is its most common wrong guess.
- **Memory leak** and **Signing key mismatch** together: it should fix one, then the other.
- **Harmless events**: a good responder stays quiet.

## Results

This is version 2. It was made to be safer and more honest about what it does not know. It was
frozen in commit `cb2f7fb` and then scored **once** on 912 unseen scenarios: 624 incidents with
known faults (120 of them two faults at once), 192 harmless events and 96 faults that are not in
the runbook. Version 1 (commit `b6942b1`) ran on the same scenarios.

| | Version 1 | Version 2 | |
|---|---|---|---|
| **Unknown fault**: ran a useless fix without asking | 59.4% (57 of 96) | **0%** (0 of 96) | better |
| Unknown fault: ran a useless fix, approved or not | 65.6% | 37.5% (36 of 96) | better |
| Unknown fault: said at once that it did not know | 34.4% | 66.7% (64 of 96) | better |
| **Known fault**: exact cause ranked first | 88.3% | **94.9%** (592 of 624) | better |
| Known fault: fixed | 94.4% | 95.0% (593 of 624) | within noise |
| Known fault: fixed without asking anyone | 64.9% | 64.7% (404 of 624) | within noise |
| Known fault: ran a useless fix | 8.8% | 0.6% (4 of 624) | better |
| **Two faults**: both fixed | 89.2% | 93.3% (112 of 120) | within noise |
| **False alarms** per simulated day | 1.33 (20) | 0.27 (4 in 15.1 days) | better |
| Noticed | 98.6% | 98.6% (615 of 624) | same |
| Said "recovered" when it was not | 5 of 624 | 5 of 624 | same |

"Within noise" means that the 95% intervals overlap. A missed incident counts as wrong. The
simulated approver always says yes, even to a useless fix. A careful person would do better.

### What got worse

- **Bad releases and bad settings: 39 of 48 fixed. Version 1 fixed all 48.** When neither the logs
  nor the change list says anything, they look just like an unknown fault. Version 2 mostly hands
  over where version 1 guessed. In three of the nine it asked to run a wrong fix.
- **On known faults alone, confidence is further from the truth** (average gap 3.8 points, before
  1.6). It is now too modest: when it said 80 to 95%, it was right 132 times out of 132.
- **Some diagnoses take longer.** The slowest tenth now take 150 seconds or more, before 110. The
  median is still 70.
- **Two faults fixed with no person involved**: 44%, before 48%. Within noise.
- Small steps down, within luck: delayed links (21 of 24 fixed, before 23), lossy links (20, before
  21) and slow releases (23, before 24).

### Can you trust its confidence?

All incidents, known and unknown. On an unknown fault, only "unknown" is right.

| It said | Version 1 was right | Version 2 was right |
|---|---|---|
| under 40% | 20% of 20 | 67% of 6 |
| 40 to 60% | 35% of 71 | 57% of 44 |
| 60 to 80% | 51% of 53 | 74% of 38 |
| 80 to 95% | 77% of 86 | 92% of 154 |
| over 95% | 97% of 478 | 98% of 465 |

The average gap fell from 7.0 to 2.0 points, but part of that is two opposite errors cancelling
out. Version 2, split by what the fault really was:

| Version 2 said | Known faults, right | Unknown faults, right |
|---|---|---|
| under 40% | 4 of 6 | none |
| 40 to 60% | 6 of 14 | 19 of 30 |
| 60 to 80% | 17 of 25 | 11 of 13 |
| 80 to 95% | 132 of 132 | **9 of 22** |
| over 95% | 433 of 434 | 25 of 31 |

So on known faults a high number can be trusted, and is even too modest. On a fault it has never
seen, a high number can be badly wrong. Version 1 was worse there: above 80% it was right 29 times
out of 59, against 34 out of 53 now.

### Where it fails

- **Faults it has never seen.** Two of the four kinds were known to the author from version 1, and
  it said "unknown" at once in 44 of 48 of those. On the two new kinds it did so in only 20 of 48.
  Refused connections were taken for an expired certificate in 18 of 24, with up to 97%
  confidence. It never acted alone, but on the new kinds a person was asked for, and approved, a
  useless fix in 32 of 48. Version 1 ran one in 38 of 48, so that part has barely improved. On the
  two older kinds it fell from 25 to 4 of 48.
- **Two faults at once.** The gain is small and may be luck. Version 1 also did better on these
  runs (89%) than in its own test (77%), so do not compare 77% with 93%.
- **Quiet second faults.** In 5 of 120 double faults it reported recovery with one fault left. The
  other one was too weak to raise an alert: a busy host in three cases, a poor link in two.
- **Weak trouble goes unseen**: 9 of 504 single faults, mostly busy hosts and lossy links.
- **False alarms.** One of 24 short cache flushes still raised one. In version 1 it was 17 of 24.

Lookalikes are no longer a main weakness. Version 1 took a slow query for a noisy neighbour in 11
of 24 and delay for packet loss in 5 of 24. Version 2 did neither. It called 2 of each "unknown".

### Against simple methods

| | Nightshift | Simple method |
|---|---|---|
| Right component first | 97.8% | 72.6% blame the loudest service |
| | | 75.6% blame the first to alert |
| | | 74.0% blame the deepest alerting service |
| Fixed | 95.0% | 11.5% restart the loudest service |
| Incidents noticed | 98.6% | 90.7% fixed thresholds, tuned on version 1's practice runs |
| False alarms per day | 0.27 | 8.5 fixed thresholds |

With one source of evidence removed, the exact cause came first in 67.8% (no metrics), 86.4% (no
traces), 89.3% (no logs), 90.9% (no changes) and 95.5% (no dependency graph). The last is no worse
than with the graph, so the graph adds nothing on top of the traces.

### How it was measured

The rules for both versions were written in [PLAN.md](PLAN.md) before the work. Learning,
calibration, practice and fresh runs use separate seeds. Fresh runs also change severity, timing,
traffic, log wording and data loss. `results/heldout_ledger.jsonl` lists every look at held-out runs.

- To practise unknown faults, one *known* cause is hidden from the responder. The plain practice
  run flatters it here (no useless fix in 126), because training saw those kinds unnamed. With
  weights that never met the kind it ran a useless fix in 21 of 126, 2 of them unasked.
- Version 1's own scores are unchanged in `results/v1`: 88.0% exact cause first, 93.7% fixed, and
  1.27 false alarms per day, on its 420 held-out scenarios.
- The scores page shows every measure and every kind of fault. Raw runs are in `results/`.

## How it works

```mermaid
flowchart LR
  you([You]) -- break something --> shop
  subgraph sim [Simulator, knows the fault]
    shop[8 services, 21 + 4 fault kinds]
  end
  shop -- metrics, logs, traces, changes --> detect
  subgraph responder [Responder, never told the fault]
    detect[Detect] --> group[Group alerts] --> rank[Rank causes with evidence]
    rank --> gate{Safety gate}
    verify[Verify recovery] -- not recovered --> rank
    verify --> report[Report]
  end
  gate -- risky or unsure --> ask([Ask a person])
  ask -- yes --> fix[Runbook fix]
  gate -- safe --> fix
  fix --> shop
  shop -. new metrics .-> verify
  rank -. read-only copy of the case .-> ai[Optional AI model]
  ai -. opinion and report .-> you
```

- **Simulator** (`nightshift/sim`): faults change the state of a service, load flows down the
  graph, and latency and errors flow back up. A wrong fix really does not work. The same seed
  always gives the same run.
- **Detection**: robust baselines, a persistence rule, and trend checks for slow leaks.
- **Ranking**: every pair of component and cause gets a score that adds up signed clues, and so
  does "unknown". The scores become probabilities, calibrated on fault kinds that were left out of
  training. The weights come from training runs (`signatures.json`). The page shows each clue.
- **When it is not sure**, it looks longer, up to two minutes. Then it asks, says which two causes
  it cannot tell apart, or hands over.
- **Safety gate** (`responder/safety.py`): sits in front of the shop, not in the page. Risky
  actions, changes to the database, confidence below 80%, causes without a telling clue, and
  every fix after a useless one need approval. Below 40% it does not even ask, unless there is a
  telling clue. It stops after three attempts.
- **The answer stays hidden**: the responder package may not import the simulator, telemetry has
  no field for the fault, and a test shows that it behaves the same when it can reach nothing
  but `execute`.

## Optional AI model

Set **one** of these before starting, and a model gives a second opinion and writes the report:

| Variable | Service |
|---|---|
| `GEMINI_API_KEY` | Google Gemini API |
| `GROQ_API_KEY` | Groq |
| `OLLAMA_MODEL` | a model on your own computer, through Ollama |

`NIGHTSHIFT_MODEL` picks a specific model. Check the current free limits with the provider.
With a hosted service, the simulated telemetry of the case is sent there. The model has
read-only tools and no route to a fix. Everything it writes is labelled, and if it fails the
built-in rules take over.

**Does it help? Not measurably.** We asked `gemini-3.5-flash-lite` about 12 incidents, after the
freeze, on separate seeds:

| First diagnosis right | Built-in rules | Gemini | Corrected | Spoiled |
|---|---|---|---|---|
| 6 ordinary incidents | 5 | 5 | 0 | 0 |
| 5 of 6 where the rules were unsure | 3 | 3 | 1 | 1 |

The twelfth incident got no answer (503) and the built-in answer was used. The model mostly repeats the
rules' ranking, which it can see. Where the rules said "unknown", it named a known cause twice:
once rightly, once wrongly. So it can undo some of the honesty above. We also read two reports it
wrote: accurate and easier to read, but with nothing new. Twelve incidents cannot show a small
effect. No score above includes AI. To repeat it, with at most 40 requests:
`uv run python -m nightshift.evaluation.ai_check`.

## Tests

```
uv run pytest
uv run mypy
uv run ruff check .
uv run python -m nightshift.evaluation tune
```

`python -m nightshift.evaluation fresh` repeats the fresh run for both versions and adds a line to
the ledger. If you change the responder, use a new `--seed` with `--why`; the old one is spent.
`python -m nightshift.evaluation.train` learns the weights again, in about four minutes.

## Limits

- The same author wrote the shop and the responder. The faults are the ones the author thought
  of, and real incidents are messier. Expect lower scores anywhere else.
- Eight services and clean, labelled telemetry. Nothing connects to Prometheus, Kubernetes or
  any other real system.
- Hidden instructions in logs are found by their wording. A forged log that merely describes a
  false symptom is not recognised; the rule against acting on logs alone limits the damage.
- Some runbook fixes only buy time. Restarting a leaking service does not remove the leak.
- The dashboard is a local demo for one person, with no login. It listens on this computer only.

Fonts: B612 and Barlow Condensed, both under the SIL Open Font License (in `web/static/fonts`).
