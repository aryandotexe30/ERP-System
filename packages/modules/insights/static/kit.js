import { html } from "/js/ui.js";

export * from "/js/ui.js";

// ── The period the whole screen shares ──────────────────────────────────
const iso = (d) => d.toLocaleDateString("en-CA");
function months(back, count) {
  const n = new Date();
  return [iso(new Date(n.getFullYear(), n.getMonth() - back - count + 1, 1)), iso(new Date(n.getFullYear(), n.getMonth() - back + 1, 0))];
}
function year() {
  const n = new Date();
  const from = n.getFullYear() - (n.getMonth() < 3 ? 1 : 0);
  return [`${from}-04-01`, `${from + 1}-03-31`];
}
const CHOICES = [["quarter", "Last 3 full months", () => months(1, 3)], ["last", "Last month", () => months(1, 1)], ["month", "This month so far", () => months(0, 1)], ["year", "This financial year", year], ["other", "Other dates"]];
const chosen = { name: "quarter", compare: "before", start: months(1, 3)[0], end: months(1, 3)[1] };

export const query = (more = {}) => `?${new URLSearchParams({ start: chosen.start, end: chosen.end, compare: chosen.compare, ...more })}`;
export const period = () => ({ start: chosen.start, end: chosen.end, compare: chosen.compare });

const option = (id, label, current) => (id === current ? html`<option value="${id}" selected>${label}</option>` : html`<option value="${id}">${label}</option>`);

/** Choose the period. Call bindPeriod after view.show. */
export const periodBar = () => html`<div class="card period"><div class="fields">
  <label>Period<select name="period">${CHOICES.map(([id, label]) => option(id, label, chosen.name))}</select></label>
  <label>From<input type="date" name="start" value="${chosen.start}"></label>
  <label>To<input type="date" name="end" value="${chosen.end}" min="${chosen.start}"></label>
  <label>Compare with<select name="compare">${option("before", "The period before", chosen.compare)}${option("year", "The same time last year", chosen.compare)}</select></label></div></div>`;

export function bindPeriod(view) {
  const bar = view.root.querySelector(".period");
  bar.onchange = (e) => {
    const { name, value } = e.target;
    if (!value) return;
    if (name === "period") {
      const dates = CHOICES.find(([id]) => id === value)[2];
      chosen.name = value;
      if (!dates) { bar.querySelector('[name="start"]').focus(); return; }
      [chosen.start, chosen.end] = dates();
    } else {
      chosen[name] = value;
      if (name !== "compare") chosen.name = "other";
      if (chosen.end < chosen.start) chosen.end = chosen.start;
    }
    view.reload();
  };
}

/** Amounts that add to a result or take from it. */
export const signed = (v, format) => html`<b class="num ${v < 0 && "late"}">${v > 0 ? "+" : ""}${format(v)}</b>`;
export const list = (points) => html`<ul class="plain">${points.map((p) => html`<li>${p}</li>`)}</ul>`;
