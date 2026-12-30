// Small helpers. All text goes through textContent, so log lines can never become markup.
export const $ = (id) => document.getElementById(id);

export function h(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === false || value === null || value === undefined) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "style") node.style.cssText = value;
    else node.setAttribute(name === "class" ? "class" : name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export function s(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

export const percent = (v, digits = 0) => (v === null || v === undefined ? "no data" : `${(v * 100).toFixed(digits)}%`);

// A model's belief is never quite certain, so rounding must not claim it is.
export const likelihood = (v) => (v > 0.995 ? "over 99%" : v < 0.005 ? "under 1%" : percent(v));

export function duration(seconds) {
  if (seconds < 90) return `${Math.round(seconds)} seconds`;
  const minutes = Math.round(seconds / 60);
  return `${minutes} minutes`;
}

export function tooltip(node, text) {
  const tip = $("tip");
  const show = (event) => {
    tip.textContent = typeof text === "function" ? text(event) : text;
    tip.hidden = false;
    const box = tip.getBoundingClientRect();
    tip.style.left = `${Math.max(8, Math.min(innerWidth - box.width - 8, event.clientX + 12))}px`;
    tip.style.top = `${Math.max(8, event.clientY - box.height - 12)}px`;
  };
  node.addEventListener("pointermove", show);
  node.addEventListener("pointerleave", () => { tip.hidden = true; });
}

// Markdown subset used by the reports: headings, bullets, bold.
export function markdown(text) {
  const root = h("div", { class: "report" });
  let list = null;
  for (const line of text.split("\n")) {
    const heading = line.match(/^(#{1,4})\s+(.*)/);
    const bullet = line.match(/^\s*[-*]\s+(.*)/);
    if (!bullet) list = null;
    if (heading) root.append(h(heading[1].length === 1 ? "h1" : "h2", {}, heading[2]));
    else if (bullet) {
      if (!list) root.append((list = h("ul")));
      list.append(h("li", {}, ...bold(bullet[1])));
    } else if (line.trim()) root.append(h("p", {}, ...bold(line)));
  }
  return root;
}

const bold = (text) => text.split(/\*\*(.+?)\*\*/).map((part, i) => (i % 2 ? h("strong", {}, part) : part));
