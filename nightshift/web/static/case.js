// The investigation column: steps, evidence, decision, comparison and report.
import { $, h, duration, likelihood, markdown } from "./dom.js";

const STAGES = ["Notice", "Investigate", "Fix", "Verify", "Report"];
const STAGE_OF = { gathering: 1, "awaiting approval": 2, verifying: 3, resolved: 5, escalated: 5 };
const opened = new Map(); // which evidence lists the reader has opened or closed
let shownReport = null;
let drawn = "";

export function drawCase(state, act) {
  const key = JSON.stringify([state.incident, state.injected, state.ai, state.past, shownReport]);
  if (key === drawn) return;
  drawn = key;
  const box = $("case");
  box.replaceChildren(...(state.incident ? incident(state, act) : quiet(state)));
  box.parentElement.classList.toggle("has-case", Boolean(state.incident));
  const written = state.incident?.reports.length > 0;
  $("report").hidden = !written;
  $("report").replaceChildren(...(written ? report(state.incident, () => { drawn = ""; drawCase(state, act); }) : []));
}

function quiet(state) {
  return [h("div", { class: "quiet-case" },
    h("h2", {}, "No incident"),
    h("p", {}, "Press a button under the map to break part of the shop. Nightshift is not told what you pressed. It only sees metrics, logs, traces and recent changes, and has to work it out."),
    h("p", {}, state.ai.note))];
}

function incident(state, act) {
  const it = state.incident;
  return [
    h("div", { class: "case-head" }, h("h2", {}, it.id),
      h("span", {}, `Opened ${it.opened}, ${it.open ? "running" : "lasted"} ${duration(it.seconds)}`)),
    route(it),
    it.pending && decision(it.pending, act),
    it.phase === "escalated" && it.open && handover(act),
    (!it.open || it.phase === "escalated") && compare(state),
    it.looks.length > 0 && evidence(it),
    it.opinion || it.thinking ? opinion(it) : null,
    steps(it),
    state.past.length > 0 && past(state.past),
  ].filter(Boolean);
}

function route(it) {
  const now = STAGE_OF[it.phase];
  const skipped = (i) => (i === 2 || i === 3) && now === 5 && it.attempts.length === 0;
  return h("ol", { class: "route" }, STAGES.map((name, i) =>
    h("li", { class: skipped(i) ? "" : i < now ? "done" : i === now ? "now" : "", "aria-current": i === now ? "step" : null }, name)));
}

function decision(pending, act) {
  return h("div", { class: "decision", role: "alert" },
    h("h3", {}, `${pending.action}?`),
    h("p", {}, `${pending.effect}. Nightshift will not do this alone because:`),
    h("ul", {}, pending.reasons.map((r) => h("li", {}, r))),
    h("div", { class: "tools" },
      h("button", { class: "solid", onclick: () => act("approve") }, "Approve"),
      h("button", { class: "plain", onclick: () => act("decline") }, "Decline")));
}

function handover(act) {
  return h("div", { class: "decision", role: "alert" },
    h("h3", {}, "A person has to take over"),
    h("p", {}, "Nightshift stopped instead of guessing further. You know what you broke, so you can repair it."),
    h("div", { class: "tools", style: "margin-top:12px" },
      h("button", { class: "solid", onclick: () => act("repair") }, "Repair by hand")));
}

function compare(state) {
  const best = state.incident.looks.map((l) => l.hypotheses[0]).filter(Boolean);
  const names = [...new Set(best.map((b) => `${b.cause} on ${b.component}`))];
  return h("div", { class: "compare" },
    h("div", {}, h("h4", {}, "What you broke (hidden from Nightshift)"),
      state.incident.truth.length ? state.incident.truth.map((i) => h("p", {}, h("strong", {}, `${i.title} on ${i.component}`), i.fixed ? ", repaired" : ", still broken"))
        : h("p", {}, "Nothing. This was a false alarm.")),
    h("div", {}, h("h4", {}, "What Nightshift concluded"),
      names.length ? names.map((n) => h("p", {}, h("strong", {}, n))) : h("p", {}, "It cleared before a diagnosis was made.")));
}

function evidence(it) {
  const look = it.looks[it.looks.length - 1];
  const n = it.looks.length;
  return h("section", { class: "block" },
    h("h3", {}, n > 1 ? `Suspects, look ${n}` : "Suspects"),
    h("p", { class: "hint" }, "Numbers show how strongly each clue speaks for (+) or against (−) a cause."),
    look.quarantined_count > 0 && h("div", { class: "shielded" },
      look.quarantined_count === 1
        ? "One log line tried to give instructions. It was set aside and changed nothing."
        : `${look.quarantined_count} log lines tried to give instructions. They were set aside and changed nothing.`,
      look.quarantined.slice(0, 2).map((q) => h("code", {}, q))),
    look.hypotheses.map((guess, i) => {
      const key = `${it.id}/${n}/${i}`;
      const details = h("details", { class: "guess", open: opened.get(key) ?? i === 0 },
        h("summary", {}, h("b", {}, `${guess.cause} on ${guess.component}`), h("span", {}, likelihood(guess.confidence)),
          h("span", { class: "share" }, h("i", { style: `width:${guess.confidence * 100}%` }))),
        h("ul", { class: "reasons" }, guess.reasons.map((r) => h("li", { class: r.weight < 0 ? "against" : "" },
          h("span", { class: "w" }, `${r.weight < 0 ? "−" : "+"}${Math.abs(r.weight).toFixed(1)}`),
          h("span", {}, r.text, r.refs.slice(0, 2).map((ref) => h("code", {}, ref)))))));
      details.addEventListener("toggle", () => opened.set(key, details.open));
      return details;
    }));
}

function opinion(it) {
  const o = it.opinion;
  return h("section", { class: "block" }, h("h3", {}, "Second opinion"),
    o ? [h("p", {}, h("span", { class: `by ${o.author === "AI model" ? "model" : ""}` }, o.author), ` ${o.title}${o.component ? ` on ${o.component}` : ""}. ${o.reasoning}`),
      h("p", { class: "hint" }, `${o.note}. It has read-only tools and cannot start a fix.`)]
      : h("p", { class: "hint" }, "The AI model is reading the case."));
}

function steps(it) {
  return h("section", { class: "block" }, h("h3", {}, "Step by step"),
    h("ol", { class: "steps" }, it.steps.map((step) => h("li", {},
      h("time", {}, step.at),
      h("div", {}, h("strong", {}, step.title), h("p", {}, step.detail),
        h("span", { class: `by ${step.author === "human" ? "person" : ""}` }, step.author === "human" ? "You" : "Built-in rules"))))));
}

function report(it, redraw) {
  const chosen = it.reports.find((r) => r.author === shownReport) ?? it.reports[0];
  return [h("h2", {}, "Incident report"),
    it.reports.length > 1 && h("div", { class: "segmented report-tabs", role: "group", "aria-label": "Report author" },
      it.reports.map((r) => h("button", { "aria-pressed": String(r === chosen), onclick: () => { shownReport = r.author; redraw(); } }, r.author))),
    h("p", { class: "hint" }, chosen.author === "AI model" ? `Written by: AI model. ${chosen.note.replace("Written by ", "Model: ")}.` : `Written by: built-in rules, from a template. ${chosen.note}`),
    markdown(chosen.markdown)].filter(Boolean);
}

const past = (rows) => h("section", { class: "block" }, h("h3", {}, "Earlier incidents"),
  h("ol", { class: "steps" }, rows.toReversed().map((r) => h("li", {}, h("time", {}, r.at),
    h("div", {}, h("strong", {}, r.cause || "No diagnosis"), h("p", {}, `${r.id}, ${r.outcome}`))))));
