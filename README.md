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

This is version 3. It repairs the main weakness of version 2: bad releases and settings that left no
trace. It was frozen in commit `55ac557` and then scored **once** on 912 scenarios that no version
had seen: 624 incidents with known faults (120 of them two faults at once), 192 harmless events and
96 faults that are not in the runbook. Version 1 (`b6942b1`) and version 2 (`cb2f7fb`) ran on the
same scenarios.

| | Version 1 | Version 2 | Version 3 |
|---|---|---|---|
| **Bad releases and settings**: fixed | 48 of 48 | 47 of 48 | **48 of 48** |
| **Unknown fault**: ran a useless fix without asking | 60.4% (58 of 96) | 0% | **0%** (0 of 96) |
| Unknown fault: ran a useless fix, approved or not | 65.6% | 38.5% (37) | 26.0% (25 of 96) |
| Unknown fault: said at once that it did not know | 34.4% | 65.6% (63) | 74.0% (71 of 96) |
| **Known fault**: exact cause ranked first | 89.3% | 96.8% | **97.1%** (606 of 624) |
| Known fault: fixed | 94.6% | 96.8% | 97.8% (610 of 624) |
| Known fault: fixed without asking anyone | 69.4% | 67.3% | 67.1% (419 of 624) |
| Known fault: ran a useless fix | 8.0% | 0.3% | 0.3% (2 of 624) |
| **Two faults**: both fixed | 84.2% | 92.5% | 95.8% (115 of 120) |
| **False alarms** per simulated day | 1.21 (18) | 0.27 (4) | 0.27 (4 in 14.9 days) |
| Noticed | 99.2% | 99.2% | 99.2% (619 of 624) |
| Said "recovered" when it was not | 4 of 624 | 3 of 624 | 3 of 624 |

Every difference between versions 2 and 3 in this table is within noise: the 95% intervals overlap.
A missed incident counts as wrong. The simulated approver always says yes, even to a useless fix. A
careful person would do better.

### Bad releases and settings that leave no trace

In its own test, version 2 fixed 39 of 48. All nine misses were **hard cases**: the change was
missing from the change list, and the fault logged nothing useful. Every other one was fixed. With an
unknown fault in the same place, seven of the nine looked exactly the same to it. So no threshold
could have helped, only new evidence. Version 1 fixed them by guessing, sometimes after wrong fixes.

Version 3 also reads which release, settings and signing key each service says it runs. If that is
missing from the change list, it is a clue. Harmless changes go unlisted too, and some reports are
late or lost, so the clue can mislead. If it is the only telling one, a person must approve the fix.

| Hard cases fixed | Version 1 | Version 2 | Version 3 |
|---|---|---|---|
| The fresh run above, unseen by all | 1 of 1 | 0 of 1 | 1 of 1 |
| Version 2's old scenarios, replayed | 9 of 9 | 0 of 9 | 9 of 9 |
| Practice scenarios built to be hard | 74 of 80 | 8 of 80 | 79 of 80 |

**Only the first row is a fair test, and it holds a single hard case.** That is why version 2 did so
well this time. The cause was found in the second row, and version 3 was worked on while looking at
the third. In those 80, versions 1 and 2 ran a useless fix in 42 and 14 cases, version 3 in none.

The gain comes from a data source that versions 1 and 2 do not read, not from better reasoning. Slow
releases gained less: hard ones in practice went from 28 to 35 of 40, where version 1 fixed 38. When
the report is lost, a silent change still looks like an unknown fault, and it is handed over.

### What got worse

Against version 2, all small enough to be luck:

- It asks a person more often: 192 of 624 known faults, before 185.
- One known fault fewer was fixed without asking: 419, before 420.
- Over all faults, confidence is 2.4 points from the truth on average, before 2.3.

Still worse than version 1:

- **Some diagnoses take longer.** The slowest tenth take 150 seconds or more, against 110.
- **Confidence on known faults is too modest**: 4.1 points from the truth on average, against 2.4.
  When it said 80 to 95%, it was right 177 times out of 178.
- Two faults fixed with no person involved: 45%, against 50%. Recovery takes 180 seconds in the
  median, against 170. Slow releases, expired certificates and DNS failures: 23 of 24 fixed each,
  against 24.

Version 3 was meant to improve the first two as well, and **did not**. Two shorter waits were tried in
practice. Each brought the slowest tenth from 130 to 120 seconds and ran one or two fewer useless
fixes, but lost a silent bad setting. Those come first, so neither was kept. Retraining did not make
the confidence on known faults better, and nothing was set by hand to make it look better.

### Can you trust its confidence?

Version 3, split by what the fault really was. On an unknown fault, only "unknown" is right.

| It said | Known faults, right | Unknown faults, right |
|---|---|---|
| under 40% | 2 of 4 | 2 of 2 |
| 40 to 60% | 6 of 11 | 4 of 7 |
| 60 to 80% | 10 of 11 | 27 of 31 |
| 80 to 95% | 177 of 178 | **10 of 22** |
| over 95% | 411 of 412 | 28 of 33 |

So on known faults a high number can be trusted. On a fault it has never seen, a high number can be
badly wrong.

### Where it fails

- **Refused connections look like an expired certificate.** It ran a useless fix in 17 of 24
  connection quota runs, each approved by the simulated person. Version 2 did the same.
- **Slow storage on the database looks like a blocked transaction**: 6 of 24, before 14.
- **Weak trouble goes unseen**: 5 of 504 single faults, all poor links and busy hosts.
- **Quiet second faults.** In 3 of 120 double faults it reported recovery with one fault left.
- **False alarms.** 4 of 24 short cache flushes raised one, as in version 2. In version 1 it was 18.

### Against simple methods

| | Nightshift | Simple method |
|---|---|---|
| Right component first | 98.2% | 73.4% blame the loudest service |
| | | 76.8% blame the first to alert |
| | | 75.3% blame the deepest alerting service |
| Fixed | 97.8% | 11.9% restart the loudest service |
| Incidents noticed | 99.2% | 92.2% fixed thresholds, tuned on version 1's practice runs |
| False alarms per day | 0.27 | 8.9 fixed thresholds |

With one source of evidence removed, the exact cause came first in 69.4% (no metrics), 87.0% (no
traces), 91.0% (no changes), 92.6% (no logs) and 97.4% (no dependency graph). The last is no worse
than with the graph, so the graph adds nothing on top of the traces.

### How it was measured

The rules for all versions were written in [PLAN.md](PLAN.md) before the work. Learning,
calibration, practice and fresh runs use separate seeds. Fresh runs also change severity, timing,
traffic, log wording and data loss. `results/heldout_ledger.jsonl` lists every look at held-out runs,
and the one replay of version 3 on version 2's old scenarios.

- The author now knows all four unknown faults from the older versions. The responder was still not
  run on them in practice. There, one *known* cause is hidden from the responder instead.
- That practice flatters it, because training saw those kinds unnamed. Plain practice gave no useless
  fix in 126. With weights that never met the kind, version 2 ran one in 21 of 126, 2 of them
  unasked. This was not repeated for version 3.
- Useless fixes without asking are rare, not impossible. In practice with unknown faults right after
  a harmless change, version 3 ran 1 in 192 unasked and 4 in all. Version 2 ran 2 and 5.
- The shop now also sends out what each service runs. In the changed shop, versions 1 and 2 gave
  exactly their old results.
- Older scores are unchanged: version 1 in `results/v1` (88.0% exact cause first, on its 420
  scenarios) and version 2 in `results/v2` (94.9%, on its 912). The scenarios differ, so compare
  versions only within one table.
- The scores page shows every measure and every kind of fault. Raw runs are in `results/`.

## How it works

```mermaid
flowchart LR
  you([You]) -- break something --> shop
  subgraph sim [Simulator, knows the fault]
    shop[8 services, 21 + 4 fault kinds]
  end
  shop -- metrics, logs, traces, changes, running versions --> detect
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
- **Unlisted changes**: what a service says it runs is compared with the change list.
- **When it is not sure**, it looks longer, up to two minutes. Then it asks, says which two causes
  it cannot tell apart, or hands over.
- **Safety gate** (`responder/safety.py`): sits in front of the shop, not in the page. Risky
  actions, changes to the database, confidence below 80%, causes without a telling clue, and
  every fix after a useless one need approval. Below 40% it does not even ask, unless there is a
  telling clue. An unlisted change alone always needs approval. A recent change is no reason to ask
  when "unknown" fits better. It stops after three attempts.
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

**Does it help? Not measurably.** This was measured with **version 2** and not repeated. We asked
`gemini-3.5-flash-lite` about 12 incidents, on separate seeds:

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

`python -m nightshift.evaluation fresh3` repeats the fresh run for all three versions and adds a line
to the ledger. `python -m nightshift.evaluation.silent` counts the hard cases again. If you change the responder, use a new `--seed` with `--why`; the old one is spent.
`python -m nightshift.evaluation.train` learns the weights again, in about four minutes.

## Limits

- The same author wrote the shop and the responder. The faults are the ones the author thought
  of, and real incidents are messier. Expect lower scores anywhere else.
- Eight services and clean, labelled telemetry. Nothing connects to Prometheus, Kubernetes or
  any other real system.
- Hidden instructions in logs are found by their wording. A forged log that merely describes a
  false symptom is not recognised; the rule against acting on logs alone limits the damage.
- It is assumed that a service can say which release, settings and key it runs. Many real ones can, but
  not all.
- Some runbook fixes only buy time. Restarting a leaking service does not remove the leak.
- The dashboard is a local demo for one person, with no login. It listens on this computer only.

Fonts: B612 and Barlow Condensed, both under the SIL Open Font License (in `web/static/fonts`).
