import { button, card, date, dueNote, empty, html } from "/js/ui.js";
import { TASK_STATUS, hrs } from "./shared.js";
import { can } from "/js/api.js";

/** Tasks as cards in columns. Drag a card, or pick its status, which also works by touch. */
export async function boardSection(view, page) {
  const { p, live, write } = page;
  const tasks = p.plan.tasks.filter((t) => !t.is_summary);
  const names = Object.fromEntries(p.plan.tasks.map((t) => [t.id, t.name]));
  const movable = live && (write || can("projects.time"));
  const face = (t) => html`<article draggable="${movable}" data-task="${t.id}">
    <b>${t.name}</b>${t.parent_id && html`<span class="sub">${names[t.parent_id]}</span>`}
    ${t.priority === "high" && t.status !== "done" && html`<span class="sub late">High priority</span>`}
    ${t.blocked_by.length > 0 && html`<span class="sub">Waits for ${t.blocked_by.join(", ")}</span>`}
    ${t.end_date && t.status !== "done" && html`<span class="sub">${t.kind === "milestone" ? "Milestone, " : ""}${date(t.end_date)}, ${dueNote(t.end_date)}</span>`}
    <div class="foot"><span class="small">${t.assignee_name || html`${t.status !== "done" && html`<span class="muted">Nobody yet</span>`}`}${t.est_hours > 0 && html` <span class="muted proj-nowrap">${hrs(t.est_hours)}</span>`}</span>
      ${movable && html`<select data-status="${t.id}" aria-label="Status of ${t.name}">${TASK_STATUS.map(([id, label]) => (id === t.status ? html`<option value="${id}" selected>${label}</option>` : html`<option value="${id}">${label}</option>`))}</select>`}</div></article>`;
  page.show(tasks.length ? html`<div class="board proj-board">${TASK_STATUS.map(([id, label]) => {
    const list = tasks.filter((t) => t.status === id);
    return html`<section data-column="${id}"><h4>${label} <span>${list.length}</span></h4>${list.map(face)}</section>`;
  })}</div>` : card("Board", empty("No tasks yet.", button("Go to the plan", "section", { to: "plan" }, "primary"), "tasks")));
  page.actions({});

  const board = view.root.querySelector(".proj-board");
  if (!board) return;
  const move = async (id, status) => {
    if (tasks.find((t) => t.id === id).status === status) return;
    try {
      await view.post(`/tasks/${id}/progress`, { status });
    } catch (err) {
      view.toast(err.message, "error");
    }
    view.reload();
  };
  board.onchange = (e) => e.target.dataset.status && move(e.target.dataset.status, e.target.value);
  board.ondragstart = (e) => e.dataTransfer.setData("text/plain", e.target.dataset.task);
  board.ondragover = (e) => {
    const column = e.target.closest("[data-column]");
    board.querySelectorAll(".is-over").forEach((c) => c !== column && c.classList.remove("is-over"));
    if (column) { e.preventDefault(); column.classList.add("is-over"); }
  };
  board.ondragend = () => board.querySelectorAll(".is-over").forEach((c) => c.classList.remove("is-over"));
  board.ondrop = (e) => {
    const column = e.target.closest("[data-column]");
    if (!column) return;
    e.preventDefault();
    move(e.dataTransfer.getData("text/plain"), column.dataset.column);
  };
}
