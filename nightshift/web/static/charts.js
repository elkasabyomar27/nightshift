// Two small line charts of what customers feel. One axis each, one line each.
import { s, tooltip } from "./dom.js";

const H = 104, LEFT = 40, RIGHT = 62, TOP = 10, BOTTOM = 20;

export function lineChart(holder, values, times, { format, least }) {
  const W = Math.max(150, holder.clientWidth); // drawn at real size, so text never shrinks
  const seen = values.filter((v) => v !== null);
  const top = nice(Math.max(least, ...seen));
  const x = (i) => LEFT + (i / (values.length - 1)) * (W - LEFT - RIGHT);
  const y = (v) => TOP + (1 - v / top) * (H - TOP - BOTTOM);
  const points = values.map((v, i) => (v === null ? null : [x(i), y(v)])).filter(Boolean);
  const line = points.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" ");
  const last = points[points.length - 1];
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Latest value ${format(seen[seen.length - 1] ?? 0)}` });
  for (const v of [0, top]) {
    svg.append(s("line", { x1: LEFT, x2: W - RIGHT, y1: y(v), y2: y(v), class: "grid" }));
    svg.append(text(LEFT - 6, y(v) + 4, format(v), "end"));
  }
  svg.append(text(LEFT, H - 4, times[0].slice(0, 5), "start"), text(W - RIGHT, H - 4, "now", "end"));
  if (last) {
    svg.append(s("polygon", { points: `${points[0][0]},${y(0)} ${line} ${last[0]},${y(0)}`, class: "area" }));
    svg.append(s("polyline", { points: line, class: "line" }));
    svg.append(s("circle", { cx: last[0], cy: last[1], r: 5, class: "dot" }));
    const label = text(last[0] + 10, last[1] + 5, format(seen[seen.length - 1]), "start");
    label.setAttribute("class", "end");
    svg.append(label);
  }
  const cross = s("line", { y1: TOP, y2: H - BOTTOM, class: "cross", visibility: "hidden" });
  const area = s("rect", { x: LEFT, y: 0, width: W - LEFT - RIGHT, height: H, fill: "transparent" });
  svg.append(cross, area);
  tooltip(area, (event) => {
    const box = area.getBoundingClientRect();
    const i = Math.round(((event.clientX - box.left) / box.width) * (values.length - 1));
    const at = Math.max(0, Math.min(values.length - 1, i));
    cross.setAttribute("x1", x(at));
    cross.setAttribute("x2", x(at));
    cross.setAttribute("visibility", "visible");
    return `${times[at]}: ${values[at] === null ? "no sample" : format(values[at])}`;
  });
  area.addEventListener("pointerleave", () => cross.setAttribute("visibility", "hidden"));
  holder.replaceChildren(svg);
}

function text(x, y, content, anchor) {
  const node = s("text", { x, y, "text-anchor": anchor });
  node.textContent = content;
  return node;
}

function nice(value) {
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 5, 10].map((m) => m * power).find((v) => v >= value);
}
