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
- **Clock skew**: not in the runbook. It should hand over, but it may try something first.
- **Memory leak** and **Signing key mismatch** together: in our run it solved only one.
- **Harmless events**: a good responder stays quiet.

## Results

420 unseen scenarios, scored **once**, after the responder was frozen in commit `b6942b1`:
300 incidents with known faults (48 of them two faults at once), 96 harmless events and 24
faults that are not in the runbook.

| 300 known incidents | Result | 95% interval |
|---|---|---|
| Noticed | 99.3% (298) | |
| Exact cause (component and kind) ranked first | **88.0%** (264) | 84% to 91% |
| Exact cause in the top three | **97.7%** (293) | 95% to 99% |
| Right component ranked first | 96.3% (289) | 94% to 98% |
| Fixed, checked against the simulator | **93.7%** (281) | |
| Fixed without asking anyone | 67.3% | |
| First fix was the right one | 91.0% (273) | |
| Said "recovered" when it was not | 1 of 300 | |
| Time to notice, simulated | median 30 s, 90% within 70 s | |
| False alarms | 1.27 per simulated day (9 in 7.1 days) | |

A missed incident counts as wrong. The simulated approver always says yes, so 93.7% is what
you get when a person approves every request. With two faults at once, "ranked first" means
that either true cause came first.

### Against simple methods

| | Nightshift | Simple method |
|---|---|---|
| Right component first | 96.3% | 73.7% blame the loudest service |
| | | 78.0% blame the first to alert |
| | | 77.7% blame the deepest alerting service |
| Fixed | 93.7% | 12.3% restart the loudest service |
| Incidents noticed | 99.3% | 90.3% fixed thresholds, tuned on the same practice runs |
| False alarms per day | 1.27 | 10.29 fixed thresholds |

With one source of evidence removed, the exact cause came first in 69.7% (no metrics), 82.7%
(no traces), 84.0% (no changes), 86.0% (no logs) and 87.3% (no dependency graph). The graph
adds almost nothing on top of the traces.

### Where it fails

- **Two faults at once.** Both were fixed in 77% (37 of 48), and both were in the first top
  three in only 52%. A full disk is part of 8 of the 11 failures: the weights were learned from
  first looks, and by the second look a full disk no longer resembles them.
- **Faults it has never seen.** It found the right service 24 times out of 24, but said at once
  that it did not know the cause only 10 times. In 13 of 24 it ran at least one useless fix
  without asking. All 24 ended with a handover.
- **Lookalikes.** Network delay is called packet loss in 7 of 12 (same repair, so all were
  fixed). A slow query is called a noisy neighbour in 6 of 12, and two of those were never
  fixed. A mild retry storm is misread in 6 of 12.
- **Middling confidence is too high.** Above 95% it was right every time (231 of 231). At 40 to
  60% it was right 26% of the time.
- **False alarms.** All nine came from one harmless event, a short cache flush.
- **Slow build-ups** are judged too early: 83% right against 90% for the others.

Practice runs scored 95.5%, so new conditions cost 7.5 points. The scores page shows every
fault kind; raw runs are in `results/`.

### How it was measured

The scoring rules were written in [PLAN.md](PLAN.md) before the code. Training, practice and
held-out runs use separate seeds; held-out runs also change severity, timing, traffic, target
service, log wording and data loss. During development the practice runs looked too easy, so
the simulator was made harder. That was before any held-out run. The command refuses to score
uncommitted code, and `results/heldout_ledger.jsonl` lists every look at the held-out runs.

## How it works

```mermaid
flowchart LR
  you([You]) -- break something --> shop
  subgraph sim [Simulator, knows the fault]
    shop[8 services, 21 + 2 fault kinds]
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
- **Ranking**: every pair of component and cause gets a score that adds up signed clues. The
  weights come from training runs (`signatures.json`). The page shows each clue and its weight.
- **Safety gate** (`responder/safety.py`): sits in front of the shop, not in the page. Risky
  actions, changes to the database, confidence below 60%, and causes supported only by log text
  all need approval. It stops after three attempts.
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

**Not tested with a real model.** The tests use fake ones, and no score includes AI.

## Tests

```
uv run pytest
uv run mypy
uv run ruff check .
uv run python -m nightshift.evaluation dev
```

`python -m nightshift.evaluation heldout` repeats the held-out run and adds a line to the
ledger. If you change the responder, use a fresh `--seed` with `--why`; the old one is spent.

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
