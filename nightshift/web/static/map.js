// The track diagram. Two fixed layouts: one for wide screens, one for phones.
import { $, s, percent } from "./dom.js";

const WIDE = {
  box: [1000, 490], plate: [168, 58],
  at: { gateway: [110, 250], auth: [400, 60], catalog: [400, 185], cart: [400, 310], orders: [400, 440],
        payments: [660, 440], cache: [890, 110], database: [890, 310] },
  wires: {
    "gateway->auth": "194,236 235,236 255,216 255,80 275,60 316,60",
    "gateway->catalog": "194,245 262,245 275,232 275,198 288,185 316,185",
    "gateway->cart": "194,255 262,255 275,268 275,297 288,310 316,310",
    "gateway->orders": "194,264 235,264 255,284 255,420 275,440 316,440",
    "auth->cache": "484,50 740,50 790,100 806,100",
    "auth->database": "484,70 700,70 720,90 720,275 740,295 806,295",
    "catalog->cache": "484,175 675,175 740,110 806,110",
    "catalog->database": "484,195 640,195 750,305 806,305",
    "cart->cache": "484,300 560,300 740,120 806,120",
    "cart->database": "484,320 806,320",
    "orders->cart": "400,411 400,339",
    "orders->payments": "484,440 576,440",
    "orders->database": "484,425 520,425 555,390 800,390 850,340",
    "payments->database": "744,440 880,440 900,420 900,339",
  },
};
const TALL = {
  box: [400, 552], plate: [116, 54],
  at: { gateway: [200, 35], auth: [66, 165], catalog: [200, 165], cart: [330, 165], orders: [330, 285],
        payments: [330, 405], cache: [66, 345], database: [200, 520] },
  wires: {
    "gateway->auth": "170,62 170,80 150,100 86,100 66,120 66,138",
    "gateway->catalog": "200,62 200,138",
    "gateway->cart": "215,62 215,85 230,100 310,100 330,120 330,138",
    "gateway->orders": "258,35 378,35 395,52 395,268 388,280",
    "auth->cache": "50,192 50,318",
    "auth->database": "90,192 90,205 140,255 140,478 155,493",
    "catalog->cache": "180,192 180,215 90,305 90,318",
    "catalog->database": "195,192 195,493",
    "cart->cache": "310,192 310,210 290,230 190,230 105,315 105,318",
    "cart->database": "290,192 290,200 215,275 215,493",
    "orders->cart": "340,258 340,192",
    "orders->payments": "330,312 330,378",
    "orders->database": "272,285 250,285 232,303 232,493",
    "payments->database": "330,432 330,500 310,520 258,520",
  },
};

const small = matchMedia("(max-width: 640px)");
let parts = null;

function build() {
  const layout = small.matches ? TALL : WIDE;
  const map = $("map");
  const [w, hgt] = layout.plate;
  map.setAttribute("viewBox", `0 0 ${layout.box.join(" ")}`);
  map.replaceChildren();
  parts = { layout, wires: {}, plates: {}, mark: s("g") };
  for (const [name, points] of Object.entries(layout.wires)) {
    const wire = s("polyline", { points, class: "wire" });
    const flow = s("polyline", { points, class: "flow" });
    map.append(s("polyline", { points, class: "wire-gap" }), wire, flow);
    parts.wires[name] = { wire, flow };
  }
  for (const [name, [x, y]] of Object.entries(layout.at)) {
    const left = x - w / 2;
    const top = y - hgt / 2;
    const label = s("text", { x: left + 30, y: top + 24, class: "plate-name" });
    label.textContent = name[0].toUpperCase() + name.slice(1);
    const read = s("text", { x: left + 11, y: top + hgt - 12, class: "plate-read" });
    const group = s("g", { class: "plate" },
      s("rect", { x: left, y: top, width: w, height: hgt, rx: 6 }),
      s("circle", { cx: left + 17, cy: top + 17, r: 7 }), label, read);
    map.append(group);
    parts.plates[name] = { group, read };
  }
  map.append(parts.mark);
}
small.addEventListener("change", () => { parts = null; });

const milliseconds = (v) => (v === null ? "? ms" : v < 10 ? `${v.toFixed(1)} ms` : `${Math.round(v)} ms`);

export function drawMap(state, suspect) {
  if (!parts) build();
  $("map").classList.toggle("paused", state.speed === 0);
  for (const link of state.links) {
    const { wire, flow } = parts.wires[link.name];
    wire.setAttribute("class", `wire ${link.lamp}`);
    const pace = link.lamp === "stop" ? "halted" : link.rps > 120 ? "busy" : link.rps < 20 ? "quiet" : "";
    flow.setAttribute("class", `flow ${pace}`);
  }
  for (const [name, service] of Object.entries(state.services)) {
    const { group, read } = parts.plates[name];
    group.setAttribute("class", `plate ${service.lamp}`);
    const errors = service.error_rate > 0.02 ? `, ${percent(service.error_rate)} fail` : "";
    read.textContent = milliseconds(service.latency_p50) + errors;
  }
  markSuspect(suspect);
}

function markSuspect(name) {
  const { layout, mark } = parts;
  mark.replaceChildren();
  if (!name) return;
  if (layout.at[name]) {
    const [x, y] = layout.at[name];
    const [w, hgt] = layout.plate;
    mark.append(s("rect", { x: x - w / 2 - 6, y: y - hgt / 2 - 6, width: w + 12, height: hgt + 12, rx: 10, class: "suspect" }));
  } else if (parts.wires[name]) {
    const line = parts.wires[name].wire;
    const middle = line.getPointAtLength(line.getTotalLength() / 2);
    mark.append(s("circle", { cx: middle.x, cy: middle.y, r: 13, class: "suspect-dot" }));
  }
}
