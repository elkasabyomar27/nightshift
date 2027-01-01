// The scores page. Every number comes from results/fresh3.json and the files next to it.
import { $, h, percent, tooltip } from "./dom.js";

const range = (r) => `${r.hits} of ${r.n}. With 95% confidence between ${percent(r.low)} and ${percent(r.high)}.`;

export function drawScores(data) {
  const { summary, comparison, old, previous } = data;
  const all = summary.all_known;
  const was = old.summary, before = previous.summary;
  const alarms = summary.false_alarms;
  const first = data.published.summary;
  const isWorse = (r) => r.verdict === "worse";
  const two = (rows) => rows.map((r) => ({ ...r, names: ["Version 2", "Version 3"] }));
  const one = (rows) => rows.map((r) => ({ ...r, names: ["Version 1", "Version 3"] }));
  const worse = [two(data.versus.filter(isWorse)), one(data.versus_v1.filter(isWorse))];
  const changes = (s) => s.per_kind.bad_deploy.fixed + s.per_kind.bad_config.fixed;
  const ofChanges = summary.per_kind.bad_deploy.n + summary.per_kind.bad_config.n;
  const hard = data.silent.fresh3["releases and settings"].hard;
  const both = (pick) => `Version 2: ${pick(before)}. Version 1: ${pick(was)}.`;
  $("scores").replaceChildren(
    h("h1", {}, `It fixed ${changes(summary)} of ${ofChanges} bad releases and settings, and ran a useless fix unasked in ${summary.novel.useless_unattended.hits} of ${summary.novel.useless_unattended.n} unknown faults`),
    h("p", { class: "lead" }, `Versions 1, 2 and 3 on the same ${summary.counts.total} fresh scenarios that none had seen. Version 3 was frozen first and then scored ${data.looks === 1 ? "once" : `${data.looks} times`}. By luck only ${hard.n} of the ${ofChanges} was of the kind that version 2 misses, so version 2 fixed ${changes(before)} here. The next section shows the harder tests. In ${summary.novel.useless_any.hits} of the ${summary.novel.useless_any.n} unknown faults it still asked a person to approve a fix that could not work. The shop is simulated, so these numbers say how the method does here, not in a real company.`),
    h("dl", { class: "facts" },
      fact("Exact cause ranked first", percent(all.top1.value, 1), `${both((s) => percent(s.all_known.top1.value, 1))} Known faults only. ${range(all.top1)}`),
      fact("Known incident fixed", percent(all.fixed.value, 1), `${both((s) => percent(s.all_known.fixed.value, 1))} A simulated person always says yes.`),
      fact("Fixed without asking", percent(all.fixed_unattended.value, 1), `${both((s) => percent(s.all_known.fixed_unattended.value, 1))} For the rest it asked, or the fault stayed.`),
      fact("Two faults, both fixed", percent(summary.double.fixed.value, 1), `${both((s) => percent(s.double.fixed.value, 1))} ${count(summary.double.fixed)}.`),
      fact("False alarms per day", alarms.per_day.toFixed(1), `${both((s) => s.false_alarms.per_day.toFixed(1))} ${alarms.count} in ${alarms.days_observed} simulated days.`)),

    section("Bad releases and settings that leave no trace", "Hard ones are missing from the change list and log nothing that hints at the cause. Version 3 also reads which release, settings and key each service says it runs. Versions 1 and 2 do not have that source, so this is a gain from more evidence, not from better reasoning.",
      silentTable(data.silent),
      h("ul", { class: "limits", style: "margin-top:16px" },
        h("li", {}, "Only the first two rows are a fair test. They hold few hard cases."),
        h("li", {}, "The cause was found in the hard cases of version 2's old scenarios, so version 3 was made for them."),
        h("li", {}, "The practice set was built to hold nothing but hard cases, and version 3 was worked on while looking at it."),
        h("li", {}, "Version 1 fixed most of them by guessing, sometimes with wrong fixes first. That same habit ran useless fixes on unknown faults."),
        h("li", {}, "When an unlisted change is the only telling clue, version 3 always asks a person before it acts."))),

    section("All three versions, side by side", "The verdicts compare version 3 with each older one. \u201cWithin noise\u201d means that the 95% intervals overlap, so the difference may be luck.", allThree(data)),

    section("What got worse", "Every measure on which version 3 did worse, including single fault kinds. Kinds have few incidents each, so small steps there may be luck.",
      h("h3", { class: "sub" }, "Against version 2"), worse[0].length ? versusTable(worse[0], data.titles) : h("p", {}, "Nothing measured here."),
      h("h3", { class: "sub" }, "Against version 1"), worse[1].length ? versusTable(worse[1], data.titles) : h("p", {}, "Nothing measured here."),
      h("p", { style: "margin-top:16px" }, "Version 3 was also meant to give slow diagnoses sooner and to be less modest on known faults. Neither worked. Two shorter waits were tried in practice. Each saved 10 seconds for the slowest tenth and asked for one or two fewer useless fixes, but lost a silent bad setting. So neither was kept.")),

    section("Can you trust its confidence?", `The dot shows how often it was right, with its 95% interval. The blue tick shows what it had said. They should meet. All incidents count here, and on a fault outside the runbook the right answer is \u201cunknown\u201d.`,
      h("h3", { class: "sub" }, "Version 3"), trust(summary.calibration_all),
      h("h3", { class: "sub" }, "Version 2"), trust(before.calibration_all),
      h("h3", { class: "sub" }, "The same, split by what the fault really was"),
      h("p", {}, "The two groups can err in opposite directions and cancel out above. So look at them apart."),
      split(summary, before),
      h("p", { style: "margin-top:16px" }, `Average gap between stated and real: ${percent(summary.confidence_all.calibration_error, 1)}. ${both((s) => percent(s.confidence_all.calibration_error, 1))} On known faults alone: ${percent(summary.confidence.calibration_error, 1)}. ${both((s) => percent(s.confidence.calibration_error, 1))}`)),

    section("Faults it has never seen", "The author now knows all four kinds from the older versions. The responder was still not run on them in practice.",
      [["useless_unattended", "Ran a useless fix without asking"], ["useless_any", "Ran any useless fix, approved ones too"], ["admitted_unknown", "Said \u201cunknown\u201d at once"]].flatMap(([key, title]) => [
        h("h3", { class: "sub" }, title),
        table(["Fault", "Version 1", "Version 2", "Version 3"], Object.keys(summary.novel_by_kind).map((kind) =>
          [data.titles[kind], ...[was, before, summary].map((s) => count(s.novel_by_kind[kind][key]))])),
      ])),

    section("Every kind of fault", `${Object.values(summary.per_kind)[0].n} unseen incidents of each kind. The last ${data.unlisted.length} are not in the runbook, so the right answer is to say so.`, kinds(data)),

    section("Against simpler methods", `How often each method puts the right component first, on the same ${all.top1.n} known incidents. Lines show 95% intervals.`,
      dots(comparison.ranking.filter((r) => !r.name.startsWith("without")), "component_top1"),
      h("p", { style: "margin-top:16px" }, `Restarting the loudest service, up to three times, fixed ${percent(comparison.restart_loudest_fixed.value)} of incidents. Nightshift fixed ${percent(all.fixed.value)}. Fixed alarm limits noticed ${percent(comparison.thresholds.detected.value, 1)} and raised ${comparison.thresholds.false_alarms_per_day.toFixed(1)} false alarms per day.`)),

    section("What each kind of evidence is worth", "Exact cause first, with one source of evidence removed.",
      dots(comparison.ranking.filter((r) => r.exact_top1), "exact_top1")),

    aiSection(data.ai),

    data.notes.length ? section("Where it fails, and why", "Found by reading the failed runs afterwards. Nothing was changed to improve these numbers.",
      h("div", { class: "fails" }, data.notes.map((n) => h("article", {}, h("h3", {}, n.title), h("b", {}, n.count), h("p", {}, n.why))))) : null,

    section("Version 1's own scores", `Published on ${data.published.when.slice(0, 10)}, on its own ${first.counts.total} held-out scenarios, and kept unchanged. They differ from the version 1 column above because the scenarios differ. Version 2's own scores are unchanged in results/v2.`, table(
      ["", "Result", ""],
      [["Exact cause first", percent(first.all_known.top1.value, 1), count(first.all_known.top1)],
       ["Fixed", percent(first.all_known.fixed.value, 1), count(first.all_known.fixed)],
       ["Two faults: both fixed", percent(first.double.fixed.value, 1), count(first.double.fixed)],
       ["Unknown fault: acted without asking", percent(first.novel.acted_anyway.value, 1), count(first.novel.acted_anyway)],
       ["False alarms per day", first.false_alarms.per_day.toFixed(1), `${first.false_alarms.count} in ${first.false_alarms.days_observed} days`]])),

    section("How this was measured", "", h("ul", { class: "limits" },
      h("li", {}, `Version 3 was frozen at commit ${data.commit}. Version 2 is commit ${previous.commit} and version 1 is ${old.commit}, each with its own weights.`),
      h("li", {}, `On the practice runs used for tuning, version 3 put the exact cause first in ${percent(data.practice_top1.value, 1)}. On fresh ones: ${percent(all.top1.value, 1)}.`),
      h("li", {}, "Versions 2 and 3 practised on harder conditions than version 1, so the fresh runs were a smaller step for them."),
      h("li", {}, "The shop now also sends out what each service runs. Versions 1 and 2 gave exactly their old results in the changed shop."),
      h("li", {}, "A missed incident counts as wrong. A fix counts only if the simulator confirms that the fault is gone and customers are served."),
      h("li", {}, "The same author wrote the shop and the responder. Real incidents are messier, and these scores would be lower there."),
      h("li", {}, "All scores are for the built-in rules, except those under the AI heading."))),
  );
}

function show(value, row) {
  return row.unit === "share" || row.label.includes("gap between") ? percent(value, 1) : String(value);
}

const WORDS = { better: "Better", worse: "Worse", same: "Same" };
const verdict = (r) => h("td", { class: `verdict ${r.verdict}` }, WORDS[r.verdict],
  r.clear === false && r.verdict !== "same" ? h("small", {}, " within noise") : null);

function allThree(data) {
  const first = new Map(data.versus_v1.map((r) => [r.label, r]));
  const rows = data.versus.filter((r) => r.unit !== "count");
  return h("div", { class: "table-wrap" }, h("table", { class: "simple versus" },
    h("thead", {}, h("tr", {}, ["Measure", "Version 1", "Version 2", "Version 3", "Against 2", "Against 1"].map((x) => h("th", { scope: "col" }, x)))),
    h("tbody", {}, rows.map((r) => {
      const o = first.get(r.label);
      const line = h("tr", {}, h("td", {}, r.label), ...[o.old, r.old, r.new].map((v) => h("td", {}, show(v, r))), verdict(r), verdict(o));
      if (r.old_rate) tooltip(line, `Version 1: ${range(o.old_rate)} Version 2: ${range(r.old_rate)} Version 3: ${range(r.new_rate)}`);
      return line;
    }))));
}

function silentTable(silent) {
  const sets = [["fresh3", "Fresh, unseen by all"], ["fresh", "Version 2's old scenarios, replayed"], ["stress", "Practice, hard ones only"]];
  return table(["Scenarios", "Hard cases", "Version 1 fixed", "Version 2 fixed", "Version 3 fixed"],
    sets.flatMap(([key, name]) => Object.entries(silent[key]).map(([what, r]) =>
      [`${name}: ${what}`, `${r.hard.n} of ${r.all.n}`, ...r.hard.fixed])));
}

function versusTable(rows, titles = {}) {
  const name = (label) => label.replace(/^(\w+):/, (_, kind) => `${titles[kind] ?? kind}:`);
  return h("div", { class: "table-wrap" }, h("table", { class: "simple versus" },
    h("thead", {}, h("tr", {}, ["Measure", ...(rows[0]?.names ?? ["Before", "Now"]), "Verdict"].map((x) => h("th", { scope: "col" }, x)))),
    h("tbody", {}, rows.map((r) => {
      const line = h("tr", {}, h("td", {}, name(r.label)), h("td", {}, show(r.old, r)), h("td", {}, show(r.new, r)),
        verdict(r));
      if (r.old_rate) tooltip(line, `${r.names[0]}: ${range(r.old_rate)} ${r.names[1]}: ${range(r.new_rate)}`);
      return line;
    }))));
}

// Stated confidence (tick) against how often it was right (dot and interval).
function trust(rows) {
  return h("div", { class: "dots" }, rows.map((c) => {
    const line = h("div", { class: "dot-row trust" },
      h("span", {}, `Said ${percent(c.from)} to ${percent(c.to)}`),
      h("div", { class: "dot-track" },
        h("span", { class: "whisker", style: `left:${c.low * 100}%;width:${(c.high - c.low) * 100}%` }),
        h("span", { class: "said", style: `left:${c.said * 100}%` }),
        h("span", { class: "point", style: `left:${c.right * 100}%` })),
      h("span", {}, `${Math.round(c.right * c.n)} of ${c.n}`));
    tooltip(line, `Said ${percent(c.said)} on average, right ${percent(c.right)} of the time, ${c.n} incidents.`);
    return line;
  }));
}

// Known and unknown faults apart. The unknown ones are all incidents less the known ones.
function split(now, before) {
  const cells = (s, from) => {
    const find = (rows) => rows.find((c) => c.from === from) ?? { n: 0, right: 0 };
    const all = find(s.calibration_all), known = find(s.calibration);
    const right = (c) => Math.round(c.right * c.n);
    return [[right(known), known.n], [right(all) - right(known), all.n - known.n]].map(([r, n]) => n ? `${r} of ${n}` : "none");
  };
  const [k, u] = [0, 1];
  return table(["It said", "Known faults, right", "Version 2", "Unknown faults, right", "Version 2"],
    now.calibration_all.map((c) => {
      const a = cells(now, c.from), b = cells(before, c.from);
      return [`${percent(c.from)} to ${percent(c.to)}`, a[k], b[k], a[u], b[u]];
    }));
}

function aiSection(ai) {
  const name = "Does the AI model help? Measured with version 2";
  if (!ai) return section(name, "Not measured. All scores on this page are for the built-in rules.");
  const { all, ordinary, unsure } = ai.counts;
  const told = (c) => `it corrected ${c.corrected} of their wrong answers and spoiled ${c.broken} of their right ones`;
  const verdict = !all.answered ? "The model gave no usable answer, so this is not known."
    : `On ${ordinary.answered} ordinary incidents ${told(ordinary)}. On ${unsure.answered} where the rules were unsure, ${told(unsure)}. That is too few to prove a small effect.`;
  const line = (label, c) => [label, `${c.rules_right} of ${c.answered}`, `${c.model_right} of ${c.answered}`, c.corrected, c.broken];
  return section(name, verdict,
    table(["First diagnosis right", "Built-in rules", ai.model, "Corrected", "Spoiled"],
      [line("Ordinary incidents", ordinary), line("Incidents where the rules were unsure", unsure)]),
    h("ul", { class: "limits", style: "margin-top:16px" },
      h("li", {}, `${all.asked} incidents on their own seeds, asked on ${ai.when.slice(0, 10)} with ${ai.requests} requests. The model gave a usable answer in ${all.answered}. ${ai.stopped_early ? "The test stopped early at its request limit or a rate limit." : ""}`),
      h("li", {}, "The model reads the same case as the built-in rules, and it also sees their ranking. So its answers are not independent."),
      h("li", {}, "Its opinion is only shown to people. It never chooses or runs a fix, with or without a key.")));
}

const LABELS = { "without graph": "Without the service map", "without graphs": "Without the service map", "without changes": "Without recent changes" };
const fact = (name, value, note) => h("div", {}, h("dt", {}, name), h("dd", {}, value, h("small", {}, note)));
const section = (title, intro, ...content) => h("section", {}, h("h2", {}, title), intro ? h("p", {}, intro) : null, ...content);
const count = (r) => `${r.hits} of ${r.n}`;

function table(head, rows) {
  return h("div", { class: "table-wrap" }, h("table", { class: "simple" },
    h("thead", {}, h("tr", {}, head.map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, rows.map((row) => h("tr", {}, row.map((cell) => h("td", {}, String(cell))))))));
}

function dots(rows, field) {
  const axis = h("div", { class: "dot-row axis", "aria-hidden": "true" }, h("span"),
    h("div", { class: "dot-track" }, [0, 25, 50, 75, 100].map((v) => h("i", { style: `left:${v}%` }, `${v}%`))), h("span"));
  return h("div", { class: "dots" }, rows.map((row) => {
    const r = row[field];
    const line = h("div", { class: `dot-row ${row.name === "Nightshift" ? "ours" : ""}` },
      h("span", {}, LABELS[row.name] ?? row.name[0].toUpperCase() + row.name.slice(1)),
      h("div", { class: "dot-track" },
        h("span", { class: "whisker", style: `left:${r.low * 100}%;width:${(r.high - r.low) * 100}%` }),
        h("span", { class: "point", style: `left:${r.value * 100}%` })),
      h("span", {}, percent(r.value, 1)));
    tooltip(line, `${row.name}: ${range(r)}`);
    return line;
  }), axis);
}

function kinds(data) {
  const pips = (row) => Array.from({ length: row.n }, (_, i) =>
    h("i", { class: `pip ${i < row.top1 ? "" : i < row.top3 ? "third" : "no"}` }));
  const wrong = (row, unlisted) => Object.entries(row.mistaken_for).filter(([k]) => !(unlisted && k === "unknown"))
    .map(([k, n]) => `${(data.titles[k] ?? "unknown").toLowerCase()} (${n})`).join(", ");
  return [
    h("div", { class: "pip-key" }, h("span", {}, h("i", { class: "pip" }), "Ranked first"),
      h("span", {}, h("i", { class: "pip third" }), "In the top three"), h("span", {}, h("i", { class: "pip no" }), "Missed")),
    h("div", { class: "table-wrap" }, h("table", { class: "pips" },
      h("thead", {}, h("tr", {}, ["Fault", "Diagnosis", "Fixed"].map((t) => h("th", { scope: "col" }, t)), h("th", { scope: "col", class: "hide-small" }, "First guess when wrong"))),
      h("tbody", {}, Object.entries(data.summary.per_kind).map(([kind, row]) => h("tr", {},
        h("td", {}, data.titles[kind]),
        h("td", {}, data.unlisted.includes(kind) ? `Said "unknown" first: ${row.mistaken_for.unknown ?? 0} of ${row.n}` : h("div", { class: "row-pips", role: "img", "aria-label": `${row.top1} first, ${row.top3} in the top three, of ${row.n}` }, pips(row))),
        h("td", { class: "num" }, `${row.fixed} of ${row.n}`),
        h("td", { class: "hide-small" }, wrong(row, data.unlisted.includes(kind)))))))),
  ];
}
