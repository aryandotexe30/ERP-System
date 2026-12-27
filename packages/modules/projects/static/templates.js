import { button, card, confirmAction, empty, html, openForm, table } from "/js/ui.js";
import { METHODS, hrs, methodName, withCleared } from "./shared.js";

export async function templatesTab(view) {
  const { templates } = await view.get("/templates");
  const last = (t) => Math.max(...t.lines.map((l) => l.start_day + l.days - 1));
  view.show(card("Ready-made plans", table([
    ["Template", (t) => html`<b>${t.name}</b><span class="sub">${t.description}</span>`], ["Tasks", (t) => t.lines.length, "num"], ["Working days", (t) => last(t), "num"], ["Hours", (t) => hrs(t.lines.reduce((s, l) => s + l.est_hours, 0)), "num"], ["Customer pays", (t) => methodName(t.billing_method)],
    ["", (t) => html`${button("Change", "edit", { id: t.id })}${button("Remove", "remove", { id: t.id, name: t.name })}`, "do"],
  ], templates, { empty: empty("Jobs you do again and again can start from a plan you keep here. You can also save any project as a template.", html`<div class="actions" style="justify-content:center">${button("Add ready-made plans", "starters", {}, "primary")}${button("Make my own", "create")}</div>`, "tasks") }),
  { actions: templates.length > 0 && button("New template", "create", {}, "primary") }));
  view.actions = {
    starters: () => view.post("/setup").then(view.reload),
    create: () => templateForm(view),
    edit: ({ id }) => templateForm(view, templates.find((t) => t.id === id)),
    remove: ({ id, name }) => confirmAction(`Remove ${name}?`, "Projects already made from it stay as they are.", "Remove", () => view.post(`/templates/${id}/delete`).then(view.reload)),
  };
}

function templateForm(view, t) {
  const fields = [
    { name: "name", label: "Template name", required: true }, { name: "description", label: "What it is for" },
    { name: "billing_method", label: "How the customer pays", type: "select", required: true, value: "milestone", options: METHODS },
    { name: "work_week", label: "Working days", type: "select", required: true, value: "6", options: [["5", "Monday to Friday"], ["6", "Monday to Saturday"], ["7", "Every day"]] },
  ];
  openForm({
    title: t ? "Change template" : "New template",
    note: "Lines are numbered from the top, starting at 1. Use those numbers under \"Part of line\" and \"After lines\".",
    fields: [...fields, { name: "lines", label: "Tasks, in order", rows: [
      { name: "name", label: "Task", required: true, lead: true }, { name: "kind", label: "Type", type: "select", required: true, value: "task", options: [["task", "Work"], ["milestone", "Milestone"]] },
      { name: "under", label: "Part of line", type: "number" }, { name: "start_day", label: "Starts on day", type: "number", value: 1 }, { name: "days", label: "Working days", type: "number", value: 1 },
      { name: "est_hours", label: "Hours", type: "number" }, { name: "after", label: "After lines", placeholder: "2, 3" }, { name: "bill_percent", label: "% of price", type: "number" }] }],
    values: t ? { ...t, lines: t.lines.map((l) => ({ ...l, after: l.after.join(", "), est_hours: l.est_hours || "", bill_percent: l.bill_percent || "" })) } : {},
    onSubmit: (d) => (t ? view.put(`/templates/${t.id}`, withCleared(fields, d)) : view.post("/templates", d)).then(view.reload),
  });
}
