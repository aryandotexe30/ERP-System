import { can } from "/js/api.js";
import { badge, html, icon } from "/js/ui.js";

export const METHODS = [["milestone", "In stages, as milestones are done"], ["fixed", "Fixed price, in parts"], ["time_materials", "By hours and materials used"], ["non_billable", "Nobody, this is internal work"]];
export const methodName = (id) => ({ milestone: "In stages", fixed: "Fixed price", time_materials: "By hours used", non_billable: "Internal" })[id];
export const TASK_STATUS = [["todo", "To do"], ["in_progress", "Working on it"], ["review", "Being checked"], ["done", "Done"]];
export const CATEGORIES = [["labour", "Team hours"], ["material", "Materials"], ["expense", "Expenses"], ["subcontract", "Contractors"]];
export const nameOf = (pairs, id) => (pairs.find(([v]) => v === id) || [])[1] || "";
export const taskBadge = (t) => badge({ todo: "draft", in_progress: "running", review: "info", done: "done" }[t.status], nameOf(TASK_STATUS, t.status));

export const plans = () => can("projects.write");
export const approves = () => can("projects.approve");
export const bills = () => can("projects.bill");
export const seesMoney = () => approves() || bills();

export const hrs = (n) => `${Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 1 })} h`;
export const pct = (n) => (n === null || n === undefined ? "–" : `${Math.round(n)}%`);
export const isoDay = (d) => d.toLocaleDateString("en-CA");
export const addDays = (iso, n) => { const d = new Date(`${iso}T00:00:00`); d.setDate(d.getDate() + n); return isoDay(d); };
export const daysBetween = (a, b) => Math.round((new Date(`${b}T00:00:00`) - new Date(`${a}T00:00:00`)) / 86400000);
export const shortDate = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

/** Forms leave out empty fields. When editing, an emptied field must be sent as cleared. */
export const withCleared = (fields, data) => ({ ...Object.fromEntries(fields.filter((f) => !f.rows).map((f) => [f.name, null])), ...data });

const PICTURE = { danger: "alert", warn: "alert", info: "clock" };
export const alertList = (alerts) => html`<ul class="todo">${alerts.map((a) => html`<li class="is-${a.level}"><span class="mark">${icon(PICTURE[a.level])}</span><span class="what"><b>${a.text}</b></span></li>`)}</ul>`;

export const sections = (list, current) => html`<div class="tabs" role="tablist">${list.map(([id, label]) =>
  html`<button type="button" role="tab" aria-selected="${id === current}" class="tab ${id === current && "active"}" data-act="section" data-args="${JSON.stringify({ to: id })}">${label}</button>`)}</div>`;

// The plan, the schedule and the weekly sheet need shapes the shared stylesheet does not have.
const STYLES = `
.proj-progress { display: flex; align-items: center; gap: 8px; min-width: 116px; }
.proj-progress .meter { flex: 1; min-width: 56px; }
.proj-nowrap { white-space: nowrap; }
.proj-indent { display: inline-block; }
.proj-wbs { color: var(--muted); font-variant-numeric: tabular-nums; margin-right: 6px; }
.proj-sum > td { font-weight: 650; }
.proj-gantt { position: relative; overflow-x: auto; border: 1px solid var(--border); border-radius: 8px; }
.proj-gantt-in { position: relative; }
.proj-row { display: flex; height: 38px; border-top: 1px solid var(--border); }
.proj-row.is-head { height: 46px; border-top: 0; }
.proj-name { position: sticky; left: 0; z-index: 3; flex: none; display: flex; align-items: center; padding: 0 10px; background: var(--surface); border-right: 1px solid var(--border-strong); font-size: 0.92rem; }
.proj-name > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.proj-lane { position: relative; flex: none; }
.proj-tick { position: absolute; top: 0; bottom: 0; border-left: 1px solid var(--border); padding: 4px 0 0 5px; font-size: 0.8rem; color: var(--muted); white-space: nowrap; }
.proj-tick b { display: block; color: var(--text); font-weight: 600; min-height: 1.3em; }
.proj-bar { position: absolute; top: 9px; height: 18px; border-radius: 4px; background: color-mix(in srgb, var(--series-1) 38%, var(--surface)); overflow: hidden; }
.proj-bar > i { display: block; height: 100%; background: var(--series-1); }
.proj-bar.is-critical { background: color-mix(in srgb, var(--series-2) 38%, var(--surface)); }
.proj-bar.is-critical > i { background: var(--series-2); }
.proj-bar.is-sum { top: 14px; height: 8px; background: var(--border-strong); border-radius: 2px; }
.proj-bar.is-sum > i { background: var(--text); }
.proj-bar.can-move { cursor: grab; touch-action: pan-x; }
.proj-bar.is-moving { cursor: grabbing; opacity: 0.75; outline: 2px solid var(--marigold); }
.proj-base { position: absolute; top: 30px; height: 3px; border-radius: 2px; background: var(--border-strong); }
.proj-stone { position: absolute; top: 11px; width: 14px; height: 14px; rotate: 45deg; border-radius: 2px; background: var(--text); }
.proj-stone.is-critical { background: var(--series-2); }
.proj-stone.is-done { background: var(--ok); }
.proj-now { position: absolute; top: 46px; bottom: 0; width: 2px; background: var(--danger); z-index: 2; pointer-events: none; }
.proj-lines { position: absolute; left: 0; top: 0; pointer-events: none; z-index: 1; }
.proj-lines path { fill: none; stroke: var(--muted); stroke-width: 1.2; }
.proj-key { display: flex; flex-wrap: wrap; gap: 6px 18px; margin-top: 10px; color: var(--muted); font-size: 0.89rem; }
.proj-key i { display: inline-block; width: 18px; height: 9px; border-radius: 2px; margin-right: 6px; background: var(--k); }
.proj-board article { cursor: default; }
.proj-board article[draggable="true"] { cursor: grab; }
.proj-board section.is-over { outline: 2px dashed var(--accent); outline-offset: -2px; }
.proj-board .foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 8px; }
.proj-board select { min-height: 32px; margin: 0; padding: 2px 6px; font-size: 0.88rem; width: auto; }
.proj-week input { width: 62px; min-height: 38px; margin: 0; padding: 4px 6px; text-align: center; }
.proj-week th:not(:first-child), .proj-week td.day { text-align: center; }
.proj-week .sent { display: block; font-size: 0.85rem; color: var(--ok); font-weight: 600; }
.proj-week .sent.is-waiting { color: var(--warn); }
.proj-week tfoot td { font-weight: 650; border-top: 1px solid var(--border-strong); }
.proj-load td.cell, .proj-load th.cell { text-align: center; }
.proj-load td.cell { font-variant-numeric: tabular-nums; }
.proj-load td.cell.is-full { background: var(--ok-soft); }
.proj-load td.cell.is-over { background: var(--danger-soft); color: var(--danger); font-weight: 650; }
.proj-load .name { position: sticky; left: 0; background: var(--surface); padding-right: 14px; }
.proj-budget { display: grid; gap: 14px; }
.proj-budget .top { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 5px; }
.proj-budget .is-over .meter > i { background: var(--danger); }
.proj-lines-preview { margin-top: 10px; }
@media (max-width: 640px) {
  .proj-week td.day { text-align: right; }
  .proj-week .day > span { display: inline-block; }
  .proj-week tfoot { display: none !important; }
  .proj-progress { min-width: 150px; }
  .proj-board { grid-auto-columns: minmax(250px, 1fr); }
  .proj-figures .kpi-card:last-child:nth-child(odd) { grid-column: 1 / -1; }
}
`;
export function addStyles() {
  if (document.getElementById("proj-styles")) return;
  const el = document.createElement("style");
  el.id = "proj-styles";
  el.textContent = STYLES;
  document.head.append(el);
}
