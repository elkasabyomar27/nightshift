// The scores page. Every number comes from results/heldout.json.
import { $, h, percent, tooltip } from "./dom.js";

const range = (r) => `${r.hits} of ${r.n}. With 95% confidence between ${percent(r.low)} and ${percent(r.high)}.`;

export function drawScores(data) {
  const { summary, comparison } = data;
  const all = summary.all_known;
  const alarms = summary.false_alarms;
  $("scores").replaceChildren(
    h("h1", {}, `The exact cause came first in ${all.top1.hits} of ${all.top1.n} unseen incidents`),
    h("p", { class: "lead" }, `That is ${percent(all.top1.value, 1)} (95% interval ${percent(all.top1.low)} to ${percent(all.top1.high)}). The incidents used new seeds, new settings and new log wording. The shop is simulated, so these numbers say how the method does here, not in a real company.`),
    h("dl", { class: "facts" },
      fact("True cause in the top three", percent(all.top3.value, 1), range(all.top3)),
      fact("Right component first", percent(all.component_top1.value, 1), range(all.component_top1)),
      fact("Incident fixed", percent(all.fixed.value, 1), `${percent(all.fixed_unattended.value)} without asking anyone. The rest had a simulated person who always says yes.`),
      fact("Time to notice", `${all.detect_median_s} s`, `Median, in simulated time. Nine in ten within ${all.detect_p90_s} s. ${all.detected.n - all.detected.hits} never noticed.`),
      fact("False alarms per day", alarms.per_day.toFixed(1), `${alarms.count} in ${alarms.days_observed} simulated days, all from short cache flushes.`)),

    section("Against simpler methods", "How often each method puts the right component first, on the same 300 incidents. Simple methods only name a service, so this comparison ignores the kind of fault. Lines show 95% intervals.",
      dots(comparison.ranking.filter((r) => !r.name.startsWith("without")), "component_top1"),
      h("p", { style: "margin-top:16px" }, `Restarting the loudest service, up to three times, fixed ${percent(comparison.restart_loudest_fixed.value)} of incidents. Nightshift fixed ${percent(all.fixed.value)}.`)),

    section("Against fixed alarm limits", "Limits were tuned on the practice runs, like Nightshift.", table(
      ["", "Nightshift", "Fixed limits"],
      [["Incidents noticed", percent(all.detected.value, 1), percent(comparison.thresholds.detected.value, 1)],
       ["Median time to notice", `${all.detect_median_s} s`, `${comparison.thresholds.detect_median_s} s`],
       ["False alarms per day", alarms.per_day.toFixed(1), comparison.thresholds.false_alarms_per_day.toFixed(1)],
       ["Harmless events that raised an alarm", percent(alarms.harmless_runs_with_alarm.value), percent(comparison.thresholds.harmless_runs_with_alarm.value)]])),

    section("What each kind of evidence is worth", "Exact cause first, with one source of evidence removed. Metrics matter most. The dependency graph adds almost nothing here, probably because traces already show who called whom.",
      dots(comparison.ranking.filter((r) => r.exact_top1), "exact_top1")),

    section("Every kind of fault", "Twelve unseen incidents of each kind. The last two kinds are not in the runbook, so naming them is impossible; the right answer is to say so.", kinds(data)),

    section("Two faults at once, and faults it has never seen", "", table(
      ["", "Result", ""],
      [["Two faults: a true cause ranked first", percent(summary.double.top1.value), count(summary.double.top1)],
       ["Two faults: both in the top three", percent(summary.double.both_in_top3.value), count(summary.double.both_in_top3)],
       ["Two faults: both fixed", percent(summary.double.fixed.value), count(summary.double.fixed)],
       ["Unknown fault: right service", percent(summary.novel.right_component.value), count(summary.novel.right_component)],
       ["Unknown fault: said it did not know at once", percent(summary.novel.admitted_unknown.value), count(summary.novel.admitted_unknown)],
       ["Unknown fault: ran a useless fix unattended", percent(summary.novel.acted_anyway.value), count(summary.novel.acted_anyway)]])),

    section("Can you trust its confidence?", "When it is very sure, it was right every time. In the middle it is too sure of itself.", table(
      ["Confidence it stated", "Average", "Actually right", "Incidents"],
      summary.calibration.map((c) => [`${percent(c.from)} to ${percent(c.to)}`, percent(c.said), percent(c.right), c.n]))),

    section("Where it fails, and why", "Found by reading the failed runs afterwards. Nothing was changed to improve these numbers.",
      h("div", { class: "fails" }, data.notes.map((n) => h("article", {}, h("h3", {}, n.title), h("b", {}, n.count), h("p", {}, n.why))))),

    section("How this was measured", "", h("ul", { class: "limits" },
      h("li", {}, `The responder was frozen at commit ${data.commit}. The unseen runs have been scored ${data.looks} time${data.looks === 1 ? "" : "s"}.`),
      h("li", {}, `On the practice runs used for tuning it scored ${percent(data.dev_top1.value, 1)}. The drop to ${percent(all.top1.value, 1)} is the price of new conditions.`),
      h("li", {}, "A missed incident counts as wrong. A fix counts only if the simulator confirms that the fault is gone and customers are served."),
      h("li", {}, "The same author wrote the shop and the responder. Real incidents are messier, and these scores would be lower there."),
      h("li", {}, "All scores are for the built-in rules. The optional AI layer was not scored."))),
  );
}

const LABELS = { "without graph": "Without the service map", "without graphs": "Without the service map", "without changes": "Without recent changes" };
const fact = (name, value, note) => h("div", {}, h("dt", {}, name), h("dd", {}, value, h("small", {}, note)));
const section = (title, intro, ...content) => h("section", {}, h("h2", {}, title), h("p", {}, intro), ...content);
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
  const wrong = (row) => Object.entries(row.mistaken_for)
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
        h("td", { class: "hide-small" }, wrong(row))))))),
  ];
}
