import { button, card, date, empty, html, today } from "/js/ui.js";
import { addDays, daysBetween, shortDate } from "./shared.js";
import { taskForm } from "./plan.js";

const HEAD = 46;
const ROW = 38;

/** The plan as bars on a calendar. Bars can be dragged to another day. */
export async function scheduleSection(view, page) {
  const { p, write } = page;
  const rows = p.plan.tasks.filter((t) => t.start_date);
  const undated = p.plan.tasks.filter((t) => !t.start_date && !t.is_summary).length;
  if (!rows.length) {
    page.show(card("Schedule", empty("Give the tasks start and finish dates to see them on a calendar.", button("Go to the plan", "section", { to: "plan" }, "primary"), "clock")));
    page.actions({});
    return;
  }
  const all = [...rows.flatMap((t) => [t.start_date, t.end_date, t.baseline_end]), p.end_date].filter(Boolean).sort();
  const first = addDays(all[0], -((new Date(`${all[0]}T00:00:00`).getDay() + 6) % 7)); // from a Monday
  const total = daysBetween(first, all[all.length - 1]) + 8;
  const names = view.root.clientWidth < 640 ? 130 : 270;
  const px = Math.min(Math.max((view.root.clientWidth - names - 50) / total, 9), 34);
  const x = (iso) => daysBetween(first, iso) * px;
  const offDays = 7 - p.work_week;
  // Weekly days off are shaded behind every row.
  const shade = offDays ? `background:repeating-linear-gradient(90deg, transparent 0 ${p.work_week * px}px, var(--surface-2) 0 ${7 * px}px)` : "";
  const weeks = Array.from({ length: Math.ceil(total / 7) }, (_, i) => addDays(first, i * 7));
  const month = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { month: "short", year: "numeric" });
  const at = Object.fromEntries(rows.map((t, i) => [t.id, i]));
  const mid = (i) => HEAD + i * ROW + 18;
  const links = rows.flatMap((t) => t.waits_for.filter((w) => w.id in at).map((w) => {
    const from = rows[at[w.id]];
    const x1 = names + x(from.end_date) + (from.kind === "milestone" ? px / 2 + 9 : px);
    const x2 = names + x(t.start_date) + (t.kind === "milestone" ? px / 2 - 9 : 0);
    const [y1, y2] = [mid(at[w.id]), mid(at[t.id])];
    const bend = x2 - x1 > 10 ? x1 + 5 : x2 - 7;
    const side = y2 > y1 ? 1 : -1;
    const route = bend >= x1 ? `H${bend}V${y2}` : `h5V${y2 - side * 17}H${bend}V${y2}`;
    return `M${x1} ${y1}${route}H${x2}m-4 -3l4 3l-4 3`;
  }));
  const tip = (t) => `${t.name}: ${date(t.start_date)}${t.end_date !== t.start_date ? ` to ${date(t.end_date)}` : ""}${t.assignee_name && `, ${t.assignee_name}`}. ${Math.round(t.progress_pct)}% done.${t.slack_days ? ` Can slip ${t.slack_days} working days.` : t.critical ? " Any delay moves the finish." : ""}`;
  const bar = (t) => {
    const tone = t.critical && "is-critical";
    if (t.kind === "milestone") return html`<div class="proj-stone ${tone} ${t.status === "done" && "is-done"}" style="left:${x(t.start_date) + px / 2 - 7}px" data-tip="${tip(t)}"></div>`;
    const canMove = write && !t.is_summary && t.status !== "done";
    return html`<div class="proj-bar ${tone} ${t.is_summary && "is-sum"} ${canMove && "can-move"}" data-bar="${canMove ? t.id : ""}" style="left:${x(t.start_date)}px;width:${Math.max((daysBetween(t.start_date, t.end_date) + 1) * px - 2, 4)}px" data-tip="${tip(t)}"><i style="width:${t.progress_pct}%"></i></div>`;
  };
  page.show(card("Schedule", html`<div class="proj-gantt" tabindex="0" aria-label="Schedule"><div class="proj-gantt-in" style="width:${names + total * px}px">
      <div class="proj-row is-head"><div class="proj-name" style="width:${names}px"></div><div class="proj-lane" style="width:${total * px}px">${weeks.map((w, i) => html`<div class="proj-tick" style="left:${i * 7 * px}px"><b>${i === 0 || month(w) !== month(weeks[i - 1]) ? month(w) : ""}</b>${new Date(`${w}T00:00:00`).getDate()}</div>`)}</div></div>
      ${rows.map((t) => html`<div class="proj-row"><div class="proj-name" style="width:${names}px"><span style="padding-left:${t.depth * 14}px" title="${t.name}">${t.is_summary ? html`<b>${t.name}</b>` : write ? html`<button type="button" class="link" style="font-weight:500;color:inherit" data-act="edit" data-args="${JSON.stringify({ id: t.id })}">${t.name}</button>` : t.name}</span></div>
        <div class="proj-lane" style="width:${total * px}px;${shade}">${bar(t)}${t.baseline_end && !t.is_summary && t.slip_days > 0 && html`<div class="proj-base" style="left:${x(t.baseline_start)}px;width:${(daysBetween(t.baseline_start, t.baseline_end) + 1) * px - 2}px" data-tip="First plan: ${date(t.baseline_start)} to ${date(t.baseline_end)}"></div>`}</div></div>`)}
      <svg class="proj-lines" width="${names + total * px}" height="${HEAD + rows.length * ROW}" aria-hidden="true">${links.map((d) => html`<path d="${d}"></path>`)}</svg>
      ${today() >= first && daysBetween(first, today()) < total && html`<div class="proj-now" style="left:${names + x(today()) + px / 2}px"></div>`}
    </div></div>
    <div class="proj-key"><span><i style="--k:var(--series-1)"></i>Task, dark part is done</span><span><i style="--k:var(--series-2)"></i>Decides the finish date</span><span><i style="--k:var(--danger)"></i>Today</span><span><i style="--k:var(--border-strong)"></i>First plan</span></div>
    ${undated > 0 && html`<p class="muted small mt-12">${undated} ${undated === 1 ? "task has" : "tasks have"} no dates and ${undated === 1 ? "is" : "are"} not shown.</p>`}`,
  { note: `${shortDate(p.plan.start_date)} to ${date(p.plan.end_date)}${write ? ". Drag a bar to move it. Tasks that wait for it move too." : ""}` }));
  page.actions({ edit: ({ id }) => taskForm(view, p, p.plan.tasks.find((t) => t.id === id)) });

  const box = view.root.querySelector(".proj-gantt");
  if (!box) return;
  box.scrollLeft = Math.max(x(today()) - (box.clientWidth - names) / 2, 0);
  box.onpointerdown = (e) => {
    const el = e.target.closest("[data-bar]");
    if (!el?.dataset.bar || e.button !== 0 || e.pointerType === "touch") return;
    e.preventDefault();
    const t = rows[at[el.dataset.bar]];
    const start = e.clientX;
    let days = 0;
    el.setPointerCapture(e.pointerId);
    el.classList.add("is-moving");
    el.onpointermove = (m) => {
      days = Math.round((m.clientX - start) / px);
      el.style.translate = `${days * px}px 0`;
      el.dataset.tip = `${date(addDays(t.start_date, days))} to ${date(addDays(t.end_date, days))}`;
    };
    el.onpointerup = async () => {
      el.onpointermove = el.onpointerup = null;
      el.classList.remove("is-moving");
      if (!days) return;
      try {
        const saved = await view.put(`/tasks/${t.id}`, { start_date: addDays(t.start_date, days), end_date: addDays(t.end_date, days) });
        view.toast(saved.moved ? `Moved, with ${saved.moved} more behind it` : "Moved");
      } catch (err) {
        view.toast(err.message, "error");
      }
      view.reload();
    };
  };
}
