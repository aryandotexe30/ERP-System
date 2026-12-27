import { html, today } from "/js/ui.js";

export { can, state } from "/js/api.js";
export * from "/js/ui.js";

// ── The period every report shares ──────────────────────────────────────
const iso = (d) => d.toLocaleDateString("en-CA");
const month = (back) => { const n = new Date(); return [iso(new Date(n.getFullYear(), n.getMonth() - back, 1)), iso(new Date(n.getFullYear(), n.getMonth() - back + 1, 0))]; };
function year(back) {
  const n = new Date();
  const from = n.getFullYear() - (n.getMonth() < 3 ? 1 : 0) - back;
  return [`${from}-04-01`, `${from + 1}-03-31`];
}
const CHOICES = [["month", "This month", () => month(0)], ["last", "Last month", () => month(1)], ["year", "This financial year", () => year(0)], ["last_year", "Last financial year", () => year(1)], ["other", "Other dates"]];
const chosen = { name: "month", start: month(0)[0], end: month(0)[1] };

export const query = () => `?${new URLSearchParams({ start: chosen.start, end: chosen.end })}`;

/** Choose the period. Call bindPeriod after view.show. */
export const periodBar = () => html`<div class="card period"><div class="fields">
  <label>Period<select name="period">${CHOICES.map(([id, label]) => (id === chosen.name ? html`<option value="${id}" selected>${label}</option>` : html`<option value="${id}">${label}</option>`))}</select></label>
  <label>From<input type="date" name="start" value="${chosen.start}"></label>
  <label>To<input type="date" name="end" value="${chosen.end}" min="${chosen.start}"></label></div></div>`;

export function bindPeriod(view) {
  const bar = view.root.querySelector(".period");
  bar.onchange = (e) => {
    if (e.target.name === "period") {
      const dates = CHOICES.find(([id]) => id === e.target.value)[2];
      chosen.name = e.target.value;
      if (!dates) { bar.querySelector('[name="start"]').focus(); return; }
      [chosen.start, chosen.end] = dates();
    } else {
      if (!e.target.value) return;
      chosen.name = "other";
      chosen[e.target.name] = e.target.value;
      if (chosen.end < chosen.start) chosen.end = chosen.start;
    }
    view.reload();
  };
}

/** The period without days still to come, for a page that is printed. */
export const lastDay = () => (chosen.end > today() ? today() : chosen.end);
