import { button, card, confirmAction, date, dueNote, empty, html, icon, money, openForm, rupees, table } from "/js/ui.js";
import { hrs, seesMoney, taskBadge, TASK_STATUS, withCleared } from "./shared.js";
import { progressCell } from "./projects.js";

export async function planSection(view, page) {
  const { p, write } = page;
  const { tasks } = p.plan;
  const staged = p.billing_method === "milestone" && seesMoney();
  const staged_total = tasks.reduce((sum, t) => sum + (t.bill_amount || 0), 0);
  page.show(card("Plan", html`${staged && tasks.length > 0 && Math.abs(staged_total - p.contract_value) >= 1 && html`<p class="note">The milestones add up to ${rupees(staged_total)}, but the agreed price is ${rupees(p.contract_value)}. Set the amounts on the milestones so everything gets invoiced.</p>`}
    ${table([
      ["Task", (t) => html`<span class="proj-indent" style="width:${t.depth * 18}px"></span><span class="proj-wbs">${t.wbs}</span>${write ? html`<button type="button" class="link" data-act="edit" data-args="${JSON.stringify({ id: t.id })}">${t.name}</button>` : html`<b>${t.name}</b>`}
        ${t.kind === "milestone" && html`<span class="sub">Milestone${staged && t.bill_amount ? ` · ${money(t.bill_amount)}${t.billing_id ? ", invoiced" : ""}` : ""}</span>`}
        ${t.blocked_by.length > 0 && html`<span class="sub">Waits for ${t.blocked_by.join(", ")}</span>`}`],
      ["For", (t) => t.assignee_name], ["Starts", (t) => html`<span class="proj-nowrap">${date(t.start_date)}</span>`],
      ["Finishes", (t) => html`<span class="proj-nowrap">${date(t.end_date)}</span>${t.overdue && html`<span class="sub">${dueNote(t.end_date)}</span>`}${!t.overdue && t.slip_days > 0 && t.status !== "done" && html`<span class="sub">${t.slip_days} days after first plan</span>`}`],
      ["Hours", (t) => (t.est_hours || t.actual_hours ? `${hrs(t.actual_hours)} of ${hrs(t.est_hours)}` : ""), "num"],
      ["Progress", (t) => (t.is_summary ? progressCell(t.progress_pct) : html`${taskBadge(t)}${t.status === "in_progress" && t.progress_pct > 0 && html`<span class="sub">${Math.round(t.progress_pct)}%</span>`}`)],
      ["", (t) => write && html`${!t.is_summary && t.status !== "done" && button("Update", "progress", { id: t.id })}${t.kind === "task" && button("Add under", "add", { parent: t.id }, "ghost")}`, "do"],
    ], tasks, { search: tasks.length > 8 && "Find a task or person", export: `${p.project_no} plan`, empty: empty("No tasks yet. Break the job into steps, give each to someone, and set dates.", write && button("Add the first task", "add", {}, "primary"), "tasks") })}`,
  { actions: tasks.length > 0 && html`${write && button("Save as template", "template")}${write && button("Add task", "add", {}, "primary")}` }));
  page.actions({
    add: ({ parent }) => taskForm(view, p, null, parent),
    edit: ({ id }) => taskForm(view, p, tasks.find((t) => t.id === id)),
    progress: ({ id }) => progressForm(view, tasks.find((t) => t.id === id)),
    template: () => openForm({ title: "Save as template", note: "Copies the tasks, lengths, order and shares of the price, so the next job like this starts ready.", fields: [{ name: "name", label: "Template name", required: true, value: p.name, wide: true }, { name: "description", label: "What it is for", wide: true }],
      onSubmit: (d) => view.post(`/projects/${p.id}/template`, d).then(() => view.toast("Template saved")) }),
  });
}

export function progressForm(view, t) {
  openForm({
    title: t.name, submit: "Update",
    fields: t.kind === "milestone" ? [{ name: "status", label: "Is it done?", type: "select", required: true, value: t.status, options: [["todo", "Not yet"], ["done", "Yes, done"]] }]
      : [{ name: "progress_pct", label: "How much is done (%)", type: "number", required: true, value: t.progress_pct, help: "100 marks the task as done." }],
    onSubmit: (d) => view.post(`/tasks/${t.id}/progress`, d).then(view.reload),
  });
}

/** Add a task, or change one. */
export async function taskForm(view, p, t, parent) {
  const { people } = await view.get("/options");
  const { tasks } = p.plan;
  const label = (x) => `${x.wbs} ${x.name}`;
  const under = new Set(t ? [t.id] : []);
  for (const x of tasks) if (under.has(x.parent_id)) under.add(x.id);
  const own = [
    { name: "name", label: "Task", required: true, wide: true },
    !t?.is_summary && { name: "kind", label: "Type", type: "select", required: true, value: "task", options: [["task", "Work to do"], ["milestone", "Milestone: a point to reach"]] },
    { name: "parent_id", label: "Part of", type: "select", blank: "The whole project", options: tasks.filter((x) => x.kind === "task" && !under.has(x.id)).map((x) => [x.id, label(x)]) },
    { name: "assignee_id", label: "Given to", type: "select", blank: "Nobody yet", options: people.map((x) => [x.id, x.name]) },
    { name: "start_date", label: "Starts", type: "date" }, { name: "end_date", label: "Finishes", type: "date" },
    { name: "est_hours", label: "Hours of work", type: "number" },
    { name: "priority", label: "Priority", type: "select", required: true, value: "normal", options: [["low", "Low"], ["normal", "Normal"], ["high", "High"]] },
    p.billing_method === "milestone" && seesMoney() && { name: "bill_amount", label: "Invoice when reached (₹)", type: "number", help: "For milestones, before GST." },
    t && { name: "status", label: "Status", type: "select", required: true, options: TASK_STATUS },
    p.billing_method === "time_materials" && { name: "is_billable", label: "Customer pays for these hours", type: "checkbox", value: true },
    { name: "description", label: "Notes", type: "textarea", wide: true }].filter(Boolean);
  const fields = t?.is_summary ? own.filter((f) => ["name", "parent_id", "assignee_id", "priority", "description"].includes(f.name)) : own;
  const waits = { name: "after", label: "Can start only after", rows: [{ name: "id", label: "Task", type: "select", lead: true, options: tasks.filter((x) => !x.is_summary && !under.has(x.id)).map((x) => [x.id, label(x)]) }], initial: [] };
  const canWait = !t?.is_summary && waits.rows[0].options.length > 0;
  const dialog = openForm({
    title: t ? "Change task" : "Add task", fields: canWait ? [...fields, waits] : fields,
    values: t ? { ...t, after: t.waits_for.map((w) => ({ id: w.id })) } : { parent_id: parent },
    onSubmit: async (d) => {
      const body = { ...withCleared(fields, d), ...(canWait ? { after: (d.after || []).map((r) => r.id).filter(Boolean) } : {}) };
      const saved = await (t ? view.put(`/tasks/${t.id}`, body) : view.post(`/projects/${p.id}/tasks`, body));
      if (saved.moved) view.toast(`${saved.moved} later task${saved.moved === 1 ? " was" : "s were"} moved to fit`);
      view.reload();
    },
  });
  if (!t) return;
  const tools = document.createElement("div");
  tools.className = "actions";
  tools.style.marginLeft = "auto";
  tools.innerHTML = html`<button type="button" class="btn sm btn-ghost" data-move="up">Move up</button><button type="button" class="btn sm btn-ghost" data-move="down">Move down</button><button type="button" class="btn sm btn-ghost" data-delete>${icon("close")}Remove</button>`;
  dialog.querySelector(".dialog-foot").append(tools);
  tools.onclick = async (e) => {
    const el = e.target.closest("button");
    if (!el) return;
    if ("delete" in el.dataset) {
      dialog.close();
      confirmAction(`Remove "${t.name}"?`, "Tasks that waited for it no longer wait.", "Remove", () => view.post(`/tasks/${t.id}/delete`).then(view.reload));
      return;
    }
    try {
      await view.post(`/tasks/${t.id}/move`, { direction: el.dataset.move });
      dialog.close();
      view.reload();
    } catch (err) {
      view.toast(err.message, "error");
    }
  };
}
