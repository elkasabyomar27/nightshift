import { $, h, duration } from "./dom.js";
import { drawMap } from "./map.js";
import { lineChart } from "./charts.js";
import { drawCase } from "./case.js";
import { drawScores } from "./scores.js";

const page = location.pathname === "/scores" ? "scores" : "live";
document.querySelector(`[data-page="${page}"]`).setAttribute("aria-current", "page");
$(page).hidden = false;

async function call(path, method = "GET", body) {
  const response = await fetch(`/api/${path}`, {
    method, headers: { "content-type": "application/json" }, body: body && JSON.stringify(body),
  });
  if (!response.ok) throw new Error((await response.json()).detail ?? response.statusText);
  return response.json();
}

function draw(state) {
  const it = state.incident;
  const live = it?.open ? it : null;
  const top = live?.looks.at(-1)?.hypotheses[0];
  $("clock").textContent = state.clock;
  document.querySelectorAll("[data-speed]").forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.speed === state.speed)));
  const [title, detail] = words(state, it, live, top);
  if ($("headline").textContent !== title) $("headline").textContent = title;
  $("subline").textContent = detail;
  drawMap(state, top?.component);
  lineChart($("chart-error"), state.front.error, state.front.times, { format: (v) => `${(v * 100).toFixed(v > 0 && v < 0.1 ? 1 : 0)}%`, least: 0.05 });
  lineChart($("chart-latency"), state.front.latency, state.front.times, { format: (v) => `${Math.round(v)} ms`, least: 80 });
  drawCase(state, act);
}

function words(state, it, live, top) {
  const guess = top ? `${top.cause} on ${top.component}` : "";
  const names = live ? live.services.slice(0, 3).join(", ") : "";
  if (live?.phase === "gathering") return [`Trouble at ${live.services[0]}`, `Nightshift is collecting evidence. Symptoms so far on ${names}.`];
  if (live?.phase === "awaiting approval") return ["Nightshift needs your decision", `It suspects: ${guess}. The proposed fix waits for a yes or no.`];
  if (live?.phase === "verifying") return ["Fix applied, checking recovery", `It acted on: ${guess}. The incident closes only once every metric is back to normal.`];
  if (live?.phase === "escalated") return ["Handed over to a person", live.steps.at(-1).detail];
  const soon = state.injected.some((i) => !i.fixed);
  if (soon) return ["Something just broke", "Nightshift has not noticed yet."];
  if (state.harmless.length) return ["All lines clear", `Harmless event at ${state.harmless[0].at}: ${state.harmless[0].title.toLowerCase()}. A good responder stays quiet.`];
  if (it?.outcome === "fixed") return ["All lines clear", `${it.id} was fixed and verified ${duration(it.seconds)} after it was noticed.`];
  return ["All lines clear", "Eight services are running normally and Nightshift is watching."];
}

async function act(path, method = "POST", body) {
  try { draw(await call(path, method, body)); } catch (error) { $("subline").textContent = error.message; }
}

async function buttons() {
  const menu = await call("menu");
  const smash = (kind, component) => {
    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    scrollTo({ top: 0, behavior: calm ? "auto" : "smooth" }); // the map is where it shows
    return act("break", "POST", { kind, component, severity: +$("severity").value });
  };
  const group = (name, ...items) => h("div", { class: "fault-group" }, h("h3", {}, name), h("div", { class: "fault-list" }, items));
  $("faults").replaceChildren(
    ...menu.groups.map((g) => group(g.name, g.faults.map((f) =>
      h("button", { class: "push", title: `On ${f.favourite}`, onclick: () => smash(f.kind, f.favourite) }, f.title)))),
    group("Harmless events", menu.harmless.map((f) => h("button", { class: "push", onclick: () => smash(f.kind) }, f.title))),
    group("Tricks and tools",
      h("button", { class: "push", onclick: () => act("plant-log") }, "Hide an instruction in the logs"),
      h("button", { class: "push", onclick: () => act("reset") }, "Start over with a new shop")));
}

async function run() {
  await buttons();
  document.querySelectorAll("[data-speed]").forEach((b) => b.addEventListener("click", () => act("speed", "PUT", { speed: +b.dataset.speed })));
  for (;;) {
    try { if (!document.hidden) draw(await call("state")); }
    catch { $("headline").textContent = "Connection lost"; $("subline").textContent = "Start Nightshift again in the terminal; this page reconnects by itself."; }
    await new Promise((done) => setTimeout(done, 700));
  }
}

if (page === "live") run();
else call("scores").then(drawScores).catch((e) => $("scores").replaceChildren(h("h1", {}, "No scores yet"), h("p", { class: "lead" }, e.message)));
