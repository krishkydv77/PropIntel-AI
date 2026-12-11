// Tiny DOM toolkit. Text is always inserted via textContent => XSS-safe by construction (no innerHTML anywhere).
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "class") el.className = v;
    else if (k === "value") el.value = v;
    else if (k === "checked" || k === "selected" || k === "disabled" || k === "multiple") el[k] = !!v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}
export const $ = (sel, root = document) => root.querySelector(sel);
export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
export function mount(el, ...kids) { clear(el); add(el, kids); return el; }

export function toast(msg, kind = "") {
  const t = h("div", { class: "toast " + kind, role: "status" }, msg);
  document.getElementById("toasts").append(t);
  setTimeout(() => t.remove(), kind === "err" ? 7000 : 3500);
}
export const fmt = {
  date: v => v ? new Date(v + (/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? "" : "Z")).toLocaleString() : "—",
  day: v => v ? new Date(v + (/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? "" : "Z")).toLocaleDateString() : "—",
  num: v => v == null ? "—" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 }),
  pct: v => v == null ? "—" : (v * 100).toFixed(1) + "%",
  money: v => v == null ? "—" : "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 }),
};
export const chip = (v, cls) => h("span", { class: "chip " + (cls || String(v).toLowerCase().replace(/[^a-z_]/g, "_")) }, String(v).replace(/_/g, " "));
export const empty = msg => h("div", { class: "empty" }, msg);

export function table(cols, rows, opts = {}) {
  const head = h("tr", null, cols.map(c => h("th", { class: c.num ? "num" : "" }, c.label)));
  const body = rows.map(r => {
    const tr = h("tr", { class: opts.onRow ? "click" : "", onClick: opts.onRow ? () => opts.onRow(r) : null },
      cols.map(c => h("td", { class: (c.num ? "num " : "") + (c.mono ? "mono" : "") }, c.render ? c.render(r) : r[c.key] ?? "—")));
    return tr;
  });
  if (!rows.length) return empty(opts.empty || "Nothing here yet.");
  return h("div", { class: "table-wrap" }, h("table", null, h("thead", null, head), h("tbody", null, body)));
}
export function panel(title, body, actions) {
  return h("section", { class: "panel" }, h("header", null, h("h2", null, title), actions || null), h("div", { class: "body" }, body));
}
export function field(label, input) { return h("label", { class: "f" }, label, input); }
export function select(options, value, attrs = {}) {
  return h("select", attrs, options.map(o => {
    const [v, l] = Array.isArray(o) ? o : [o, o];
    return h("option", { value: v, selected: v === value }, l);
  }));
}
export function modal(title, body) {
  const bg = h("div", { class: "modal-bg", onClick: e => { if (e.target === bg) close(); } });
  const close = () => bg.remove();
  bg.append(h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title },
    h("header", null, h("h2", null, title), h("button", { class: "btn sm", onClick: close, "aria-label": "Close" }, "✕")), h("div", { class: "body" }, body)));
  document.body.append(bg);
  return { close, el: bg };
}
export function tabs(items, initial, onChange) {
  const bar = h("div", { class: "tabs", role: "tablist" });
  const draw = cur => mount(bar, items.map(([id, label]) => h("button", { class: cur === id ? "on" : "", role: "tab", onClick: () => { draw(id); onChange(id); } }, label)));
  draw(initial);
  return bar;
}
export function barChart(data, { value, label, value2 }) {
  const max = Math.max(1, ...data.map(d => Math.max(value(d), value2 ? value2(d) : 0)));
  return h("div", { class: "chart", role: "img", "aria-label": "bar chart" }, data.map(d => h("div", { class: "b", title: `${label(d)}: ${value(d)}${value2 ? " / " + value2(d) : ""}`, style: `height:${Math.max(2, 100 * value(d) / max)}%` })));
}
export const meter = (v, cls = "") => h("div", { class: "bar " + cls }, h("i", { style: `width:${Math.max(0, Math.min(100, v * 100))}%` }));
export async function download(blob, name) {
  const a = h("a", { href: URL.createObjectURL(blob), download: name });
  document.body.append(a); a.click(); a.remove();
}
