// Shared interface kit for the core screens and every module. How to use it: apps/web/UI_GUIDE.md.
import { escapeHtml, fmtMoney, state, toast } from "./api.js";
import { iconMarkup } from "./icons.js";

// ── Markup ──────────────────────────────────────────────────────────────
class Safe {
  constructor(text) { this.text = text; }
  toString() { return this.text; }
}

function toMarkup(value) {
  if (value === null || value === undefined || value === false) return "";
  if (value instanceof Safe) return value.text;
  if (Array.isArray(value)) return value.map(toMarkup).join("");
  return escapeHtml(value);
}

/** html`…` escapes every value it is given, except markup made by html`` itself. */
export function html(parts, ...values) {
  return new Safe(parts.reduce((out, part, i) => out + toMarkup(values[i - 1]) + part));
}

export const icon = (name) => new Safe(iconMarkup(name));
const attr = (on, text) => (on ? new Safe(text) : "");

// ── Figures, dates and words ────────────────────────────────────────────
export const money = fmtMoney;
export const rupees = (v) => {
  const n = Math.round(Number(v || 0));
  return (n < 0 ? "−₹" : "₹") + Math.abs(n).toLocaleString("en-IN");
};
export const rupeesShort = (v) => {
  const n = Math.abs(Number(v || 0));
  const [size, unit] = n >= 1e7 ? [1e7, " Cr"] : n >= 1e5 ? [1e5, " L"] : n >= 1e4 ? [1e3, "K"] : [1, ""];
  return `${Number(v) < 0 ? "−" : ""}₹${(n / size).toLocaleString("en-IN", { maximumFractionDigits: size === 1 ? 0 : 1 })}${unit}`;
};
export const qty = (v) => Number(v || 0).toLocaleString("en-IN", { maximumFractionDigits: 4 });
export const words = (v) => String(v || "").replace(/_/g, " ");
export const sentence = (v) => { const s = words(v); return s.charAt(0).toUpperCase() + s.slice(1); };
export const today = () => new Date().toLocaleDateString("en-CA");

const toDate = (iso) => new Date(String(iso).length === 10 ? `${iso}T00:00:00` : iso);
export const date = (iso) => (iso ? toDate(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "");
export const dateTime = (iso) => (iso ? toDate(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "");
const IS_DATE = /^\d{1,2} \p{L}+ \d{4}$/u;
export const daysUntil = (iso) => Math.round((toDate(iso) - toDate(today())) / 86400000);
export function dueNote(iso) {
  const n = daysUntil(iso);
  if (n < 0) return html`<span class="late">${-n} ${n === -1 ? "day" : "days"} late</span>`;
  return n === 0 ? "today" : n === 1 ? "tomorrow" : `in ${n} days`;
}

const TONES = {};
for (const [tone, list] of Object.entries({
  ok: "active completed closed implemented approved passed available received converted paid delivered invoiced billed won posted cleared matched ok issued resolved done effective",
  warn: "running in_progress submitted pending pending_approval pending_receipt paused firm partial partial_received partial_delivered on_hold quarantined low expiring open major rework waived verification due_soon adjusted",
  danger: "cancelled rejected failed down overdue obsolete lost bounced variance expired critical missed revoked out_of_service not_calibrated not_effective",
  muted: "draft inactive archived retired",
})) for (const status of list.split(" ")) TONES[status] = tone;

export const badge = (status, label) => html`<span class="badge badge-${TONES[status] || "info"}">${sentence(label || status)}</span>`;

// ── Pieces of a screen ──────────────────────────────────────────────────
/** A button that runs view.actions[act](data). */
export const button = (label, act, data = {}, tone = "") =>
  html`<button type="button" class="btn sm ${tone && `btn-${tone}`}" data-act="${act}" data-args="${JSON.stringify(data)}">${label}</button>`;

/** Figures in one strip: [[label, value, note?, isBad?], …] */
export const figures = (list) => html`<div class="kpi-grid">${list.filter(Boolean).map(([label, value, note, bad]) =>
  html`<div class="kpi-card"><div class="kpi-label">${label}</div><div class="kpi-value">${value}</div>${note && html`<div class="kpi-note ${bad && "bad"}">${note}</div>`}</div>`)}</div>`;

export const card = (title, body, { actions, note } = {}) => html`<section class="card">
  <div class="card-head"><div><h3>${title}</h3>${note && html`<p>${note}</p>`}</div>${actions && html`<div class="actions">${actions}</div>`}</div>${body}</section>`;

export const empty = (text, action = "", name = "folder") => html`<div class="empty">${icon(name)}<div>${text}</div>${action}</div>`;

const ROWS_SHOWN = 100;

/**
 * columns: [label, row => cell, kind?]. kind "num" aligns right, "do" holds the row's buttons.
 * options: the text for an empty table, or { empty, search: "placeholder", export: "file name" }.
 */
export function table(columns, rows, options = {}) {
  const opts = typeof options === "string" ? { empty: options } : options;
  if (!rows.length) return typeof opts.empty === "object" ? opts.empty : html`<p class="muted">${opts.empty || "Nothing here yet."}</p>`;
  const tools = (opts.search || opts.export) && html`<div class="table-tools">
    ${opts.search && html`<label class="search">${icon("search")}<span class="sr-only">${opts.search}</span><input type="search" data-filter placeholder="${opts.search}"></label><span class="muted small" data-count role="status"></span>`}
    ${opts.export && html`<button type="button" class="btn sm btn-ghost" data-export="${opts.export}">${icon("download")}Excel file</button>`}</div>`;
  const cut = rows.length > ROWS_SHOWN;
  return html`<div class="table-box ${cut && "is-cut"}">${tools}<div class="table-wrap"><table class="stack">
    <thead><tr>${columns.map(([label, , kind]) => html`<th class="${kind}" scope="col">${label || html`<span class="sr-only">Actions</span>`}</th>`)}</tr></thead>
    <tbody>${rows.map((row) => html`<tr>${columns.map(([label, cell, kind]) => {
      const value = cell(row);
      return html`<td class="${kind || (IS_DATE.test(value) && "one-line")}" data-label="${label}">${value}</td>`;
    })}</tr>`)}</tbody>
  </table></div>${cut && html`<button type="button" class="btn sm more" data-more>Show all ${rows.length}</button>`}</div>`;
}

/** Details of one record: [[label, value], …]. Empty values are left out. */
export const facts = (list) => html`<dl class="facts">${list.filter(([, v]) => v !== "" && v !== null && v !== undefined && v !== false).map(([label, value]) => html`<div><dt>${label}</dt><dd>${value}</dd></div>`)}</dl>`;

/** Lines of a statement: [label, amount, "total"?]. A total closes with the ledger's double rule. */
export const statement = (lines, format = money) => html`<table class="statement"><tbody>${lines.filter(Boolean).map(([label, amount, kind]) =>
  html`<tr class="${kind}"><td>${label}</td><td class="num">${format(amount)}</td></tr>`)}</tbody></table>`;

// ── Charts ──────────────────────────────────────────────────────────────
/** One series of columns: [{ label, value, tip }]. The latest and the highest carry their value. */
export function columnChart(points, format = rupeesShort) {
  const top = Math.max(...points.map((p) => p.value), 1);
  const labelled = new Set([points.length - 1, points.findIndex((p) => p.value === top)]);
  return html`<div class="columns" role="img" aria-label="${points.map((p) => `${p.label}: ${format(p.value)}`).join(", ")}">
    ${points.map((p, i) => html`<div class="col ${p.value <= 0 && "is-zero"}" data-tip="${p.tip || `${p.label}: ${format(p.value)}`}">${labelled.has(i) && p.value > 0 && html`<span>${format(p.value)}</span>`}
      <div class="bar" style="height:${Math.max(0, (p.value / top) * 82).toFixed(1)}%"></div></div>`)}</div>
    <div class="columns-x" aria-hidden="true">${points.map((p) => html`<span>${p.label}</span>`)}</div>`;
}

/** Horizontal bars: [{ label, value, late }] */
export function barChart(rows, format = rupees) {
  const top = Math.max(...rows.map((r) => r.value), 1);
  return html`<div class="bars">${rows.map((r) => html`<div class="bar-row ${r.late && "is-late"} ${!r.value && "is-zero"}" data-tip="${r.label}: ${format(r.value)}">
    <span>${r.label}</span><div class="bar-track"><div class="bar-fill" style="width:${((r.value / top) * 100).toFixed(1)}%"></div></div><span class="num">${format(r.value)}</span></div>`)}</div>`;
}

export const meter = (value, max, low = false) =>
  html`<div class="meter ${low && "is-low"}"><i style="width:${Math.min(100, max > 0 ? Math.max(0, (value / max) * 100) : 0).toFixed(0)}%"></i></div>`;

// ── Forms ───────────────────────────────────────────────────────────────
function input(field, value) {
  if (field.type === "file") return html`<input type="file" name="${field.name}" accept="${field.accept}">`;
  const required = attr(field.required, "required");
  if (field.type === "select") {
    return html`<select name="${field.name}" ${required}>
      ${field.required && !value ? html`<option value="">Choose…</option>` : field.required ? "" : html`<option value="">${field.blank || "None"}</option>`}
      ${field.options.map(([v, label]) => html`<option value="${v}" ${attr(String(v) === String(value ?? ""), "selected")}>${label}</option>`)}</select>`;
  }
  if (field.type === "checkbox") return html`<input type="checkbox" name="${field.name}" ${attr(value, "checked")}>`;
  if (field.type === "textarea") return html`<textarea name="${field.name}" placeholder="${field.placeholder}" ${required}>${value}</textarea>`;
  const step = attr(field.type === "number", field.signed ? 'step="any"' : 'step="any" min="0" inputmode="decimal"');
  const pattern = field.pattern && html`pattern="${field.pattern}" title="${field.patternHelp}"`;
  return html`<input type="${field.type || "text"}" name="${field.name}" value="${value ?? ""}" placeholder="${field.placeholder}" ${step} ${pattern} ${required}>`;
}

const fieldMarkup = (field, value) => (field.heading ? html`<h4 class="span">${field.heading}</h4>` : html`<label class="${field.type === "checkbox" ? "check" : ""} ${field.wide && "span"} ${field.lead && "lead"}">${field.label}${input(field, value)}${
  field.help && html`<span class="help">${field.help}</span>`}</label>`);

function readFields(scope, fields) {
  const out = {};
  for (const field of fields.filter((f) => f.name)) {
    const el = scope.querySelector(`[name="${field.name}"]`);
    if (field.type === "file") out[field.name] = el.files[0];
    else if (field.type === "checkbox") out[field.name] = el.checked;
    else if (el.value.trim() !== "") out[field.name] = el.value.trim();
  }
  return out;
}

/**
 * Open a form dialog. A field with `rows` is a repeating group.
 * onSubmit(data) may throw: the form stays open and shows the message.
 * live(data) returns a running summary for the foot of the form.
 * onChange(name, scope) runs after a field changes; scope is its line or the form, e.g. to fill in a price.
 */
export function openForm({ title, note, fields = [], values = {}, submit = "Save", tone = "primary", onSubmit, live, onChange }) {
  const dialog = document.createElement("dialog");
  const plain = fields.filter((f) => !f.rows);
  const groups = fields.filter((f) => f.rows);
  if (groups.length) dialog.className = "wide";
  const lineMarkup = (group, row = {}) => html`<div class="line">${group.rows.map((f) => fieldMarkup(f, row[f.name] ?? f.value))}
    <button type="button" class="btn btn-ghost btn-icon" data-remove aria-label="Remove this line">${icon("close")}</button></div>`;
  dialog.innerHTML = html`<form>
    <div class="dialog-head"><h3>${title}</h3>${note && html`<p>${note}</p>`}</div>
    <div class="dialog-body"><div class="fields">${plain.map((f) => fieldMarkup(f, values[f.name] ?? f.value))}</div>
      ${groups.map((g) => html`<fieldset data-group="${g.name}"><legend>${g.label}</legend>
        <div data-rows>${(values[g.name] || g.initial || [{}]).map((row) => lineMarkup(g, row))}</div>
        <button type="button" class="btn sm" data-add>${icon("plus")}Add line</button></fieldset>`)}
      <div class="error-box hidden" role="alert"></div></div>
    <div class="dialog-foot">${live && html`<div class="live" aria-live="polite"></div>`}<button class="btn btn-${tone}">${submit}</button><button type="button" class="btn" data-cancel>Cancel</button></div>
  </form>`;
  document.body.append(dialog);
  const form = dialog.querySelector("form");
  const read = () => {
    const data = readFields(form.querySelector(".fields"), plain);
    for (const g of groups) data[g.name] = [...form.querySelectorAll(`[data-group="${g.name}"] .line`)].map((row) => readFields(row, g.rows));
    return data;
  };
  const refresh = () => { if (live) form.querySelector(".live").innerHTML = toMarkup(live(read())); };
  dialog.addEventListener("close", () => dialog.remove());
  dialog.addEventListener("click", (e) => {
    if (e.target.closest("[data-cancel]")) dialog.close();
    if (e.target.closest("[data-remove]")) e.target.closest(".line").remove();
    if (e.target.closest("[data-add]")) {
      const box = e.target.closest("[data-group]");
      box.querySelector("[data-rows]").insertAdjacentHTML("beforeend", lineMarkup(groups.find((g) => g.name === box.dataset.group)));
      box.querySelector(".line:last-child :is(input, select)")?.focus();
    }
    refresh();
  });
  form.addEventListener("input", refresh);
  form.addEventListener("change", (e) => {
    if (onChange) onChange(e.target.name, e.target.closest(".line") || form);
    refresh();
  });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const save = form.querySelector(".dialog-foot .btn");
    const error = form.querySelector(".error-box");
    save.disabled = true;
    try {
      await onSubmit(read());
      dialog.close();
    } catch (err) {
      error.textContent = err.message;
      error.classList.remove("hidden");
      error.scrollIntoView({ block: "nearest" });
      save.disabled = false;
    }
  });
  refresh();
  dialog.showModal();
  return dialog;
}

/** What a form changed in a record, for a PATCH. An emptied field is sent as "" or 0. */
export function changed(fields, record, data) {
  const out = {};
  for (const { name, type } of fields.filter((f) => f.name)) {
    const blank = type === "number" ? 0 : "";
    const now = data[name] ?? blank;
    const before = record[name] ?? blank;
    const same = type === "checkbox" ? now === Boolean(Number(before)) : type === "number" ? Number(now) === Number(before) : String(now) === String(before);
    if (!same) out[name] = now;
  }
  return out;
}

/** Ask before something that is hard to undo. */
export const confirmAction = (title, note, submit, onSubmit) => openForm({ title, note, submit, onSubmit });

/** A link to the printable page of a record: invoice, quotation, sales_order, challan, purchase_order or receipt. */
export const printLink = (doc, id, label = "Print", look = "btn sm") =>
  html`<a class="${look}" href="/print.html?${new URLSearchParams({ doc, id })}" target="_blank" rel="noopener">${label}</a>`;

/** Opens the notes and attached files of a record, when Documents is switched on. The types are in dms_portals/records.py. */
export const notesLink = (type, id) => (state.bootstrap?.nav_items || []).some((n) => n.id === "inbox")
  && html`<button type="button" class="btn sm" data-notes-type="${type}" data-notes-id="${id}">Notes and files</button>`;

/** Show a printable sheet with a Print button. */
export function openSheet(body) {
  const dialog = document.createElement("dialog");
  dialog.className = "wide print";
  dialog.innerHTML = html`<div class="sheet">${body}</div><div class="dialog-foot"><button type="button" class="btn btn-primary" data-print>${icon("print")}Print or save as PDF</button><button type="button" class="btn" data-cancel>Close</button></div>`;
  document.body.append(dialog);
  dialog.addEventListener("close", () => dialog.remove());
  dialog.querySelector("[data-cancel]").onclick = () => dialog.close();
  dialog.querySelector("[data-print]").onclick = () => {
    document.body.classList.add("printing");
    window.print();
    document.body.classList.remove("printing");
  };
  dialog.showModal();
}

// ── Screens ─────────────────────────────────────────────────────────────
/**
 * Build a module's render(container, ctx) from its screens.
 * tabs: [[id, label, screen], …]; each tab gets its own address. For one screen without tabs pass { screen }.
 * A screen is async (view, args) => { … view.show(html`…`); view.actions = { … }; }
 */
export function screens({ tabs = [], screen, base = "" }) {
  return (container, ctx) => {
    const root = document.createElement("div");
    container.replaceChildren(root);
    if (screen) return open(root, ctx, { base, tabs: [] }, screen);
    const [id, , first] = tabs.find(([t]) => t === ctx.sub) || tabs[0];
    return open(root, ctx, { base, tabs }, first, id);
  };
}

/** Draw a screen. Each draw gets its own view object, so a slow answer never overwrites a newer screen. */
async function open(root, ctx, set, screen, tab, args) {
  const token = (root.viewToken = Symbol("view"));
  const get = (path) => ctx.api(set.base + path);
  const send = (method) => (path, body = {}) => ctx.api(set.base + path, { method, body: JSON.stringify(body) });
  const view = {
    root, get, post: send("POST"), put: send("PUT"), patch: send("PATCH"), api: ctx.api, toast: ctx.toast, navigate: ctx.navigate, query: ctx.query || {}, actions: {},
    /** Like get, but null when the user may not read it or it fails: for extras from another module. */
    maybe: (path) => ctx.api(set.base + path).catch(() => null),
    current: () => root.viewToken === token,
    reload: () => open(root, ctx, set, screen, tab, args),
    go: (next, nextArgs) => open(root, ctx, set, next, tab, nextArgs),
    /** Open a screen that belongs to another tab. */
    jump: (nextTab, next, nextArgs) => {
      ctx.setSub?.(nextTab);
      return open(root, ctx, set, next, nextTab, nextArgs);
    },
    show(body) {
      if (!view.current()) return;
      const bar = set.tabs.length > 1 && html`<div class="tabs" role="tablist">${set.tabs.map(([id, label]) =>
        html`<button type="button" role="tab" aria-selected="${id === tab}" class="tab ${id === tab && "active"}" data-tab="${id}">${label}</button>`)}</div>`;
      root.innerHTML = html`${bar}${body}`;
      root.querySelector(".tab.active")?.scrollIntoView({ block: "nearest", inline: "nearest" });
    },
  };
  root.oninput = null;
  root.onclick = async (e) => {
    const tabButton = e.target.closest("[data-tab]");
    if (tabButton) {
      const [id, , next] = set.tabs.find(([t]) => t === tabButton.dataset.tab);
      ctx.query = {};
      ctx.setSub?.(id);
      open(root, ctx, set, next, id);
      return;
    }
    const el = e.target.closest("[data-act]");
    if (!el) return;
    el.disabled = true;
    try {
      await view.actions[el.dataset.act](JSON.parse(el.dataset.args || "{}"));
    } catch (err) {
      ctx.toast(err.message, "error");
    } finally {
      el.disabled = false;
    }
  };
  if (!root.innerHTML) view.show(html`<div class="loading" aria-label="Loading"></div>`);
  try {
    await screen(view, args);
  } catch (err) {
    view.show(html`<div class="error-box" role="alert">${err.message}</div>`);
    return;
  }
  // An address such as #/sales/orders?do=create opens that form; ?q=text fills in the search box.
  const { do: act, q } = ctx.query || {};
  ctx.query = {};
  if (!view.current()) return;
  const box = q && root.querySelector("[data-filter]");
  if (box) { box.value = q; filterRows(box); }
  if (act && view.actions[act]) Promise.resolve().then(() => view.actions[act]({})).catch((err) => ctx.toast(err.message, "error"));
}

// ── Behaviour shared by every table and chart ───────────────────────────
function filterRows(box) {
  const wanted = box.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const host = box.closest(".table-box");
  // A long table shows its first rows. A search looks through all of them.
  if (host.querySelector("[data-more]")) host.classList.toggle("is-cut", !wanted.length);
  let shown = 0;
  const rows = [...host.querySelectorAll("tbody tr")];
  for (const row of rows) {
    const text = row.textContent.toLowerCase();
    const hit = wanted.every((w) => text.includes(w));
    row.hidden = !hit;
    row.style.display = hit ? "" : "none";
    shown += hit;
  }
  host.querySelector("[data-count]").textContent = wanted.length ? (shown ? `${shown} of ${rows.length}` : "Nothing matches") : "";
}

function exportTable(el) {
  const host = el.closest(".table-box");
  const heads = [...host.querySelectorAll("thead th")];
  const keep = heads.map((th, i) => (th.classList.contains("do") ? -1 : i)).filter((i) => i >= 0);
  const clean = (cell) => {
    const copy = cell.cloneNode(true);
    copy.querySelectorAll(".sub").forEach((s) => s.prepend(" "));
    const text = copy.textContent.replace(/\s+/g, " ").trim();
    const number = text.replace(/[₹,]/g, "").replace("−", "-");
    if (cell.classList.contains("num") && /^-?\d+(\.\d+)?$/.test(number)) return number;
    // A leading apostrophe stops a spreadsheet from running text as a formula.
    return `"${(/^[=+\-@]/.test(text) ? `'${text}` : text).replace(/"/g, '""')}"`;
  };
  const lines = [heads, ...[...host.querySelectorAll("tbody tr")].filter((r) => !r.hidden).map((r) => [...r.cells])].map((cells) => keep.map((i) => clean(cells[i])).join(","));
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob(["\ufeff" + lines.join("\r\n")], { type: "text/csv" }));
  link.download = `${el.dataset.export} ${today()}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  toast("Saved. It opens in Excel.");
}

let started = false;
export function startUi() {
  if (started) return;
  started = true;
  document.addEventListener("input", (e) => { if (e.target.matches?.("[data-filter]")) filterRows(e.target); });
  document.addEventListener("click", (e) => {
    const el = e.target.closest?.("[data-export]");
    if (el) exportTable(el);
    const notes = e.target.closest?.("[data-notes-type]")?.dataset;
    if (notes) import("/modules/dms_portals/record.js").then((m) => m.openRecord(notes.notesType, notes.notesId)).catch((err) => toast(err.message, "error"));
    const more = e.target.closest?.("[data-more]");
    if (more) { more.closest(".table-box").classList.remove("is-cut"); more.remove(); }
  });
  const tip = document.createElement("div");
  tip.className = "tip hidden";
  document.body.append(tip);
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest?.("[data-tip]");
    tip.classList.toggle("hidden", !el);
    if (!el) return;
    if (tip.textContent !== el.dataset.tip) tip.textContent = el.dataset.tip;
    tip.style.left = `${Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${Math.max(8, e.clientY - tip.offsetHeight - 12)}px`;
  });
}
