import { badge, button, card, confirmAction, date, dueNote, empty, figures, html, meter, money, openForm, rupees, table, today } from "/js/ui.js";
import { METHODS, alertList, bills, methodName, pct, plans, seesMoney } from "./shared.js";
import { projectScreen } from "./project.js";

const isOpen = (p) => !["completed", "cancelled"].includes(p.status);
export const progressCell = (value) => html`<div class="proj-progress">${meter(value, 100)}<span class="num">${pct(value)}</span></div>`;

export async function projectsTab(view) {
  const s = await view.get("/summary");
  const projects = [...s.projects.filter(isOpen), ...s.projects.filter((p) => !isOpen(p))];
  const m = s.money;
  const urgent = projects.filter((p) => p.alerts.some((a) => a.level === "danger"));
  view.show(html`
    ${projects.length > 0 && figures([
      ["Running projects", s.active, s.late ? `${s.late} running late` : "All on time", s.late > 0],
      seesMoney() && ["Ready to invoice", rupees(m.ready_to_invoice), "Finished and not billed yet"],
      seesMoney() && ["Customers owe", rupees(m.owed), "On project invoices"],
      seesMoney() && ["Expected profit", rupees(m.forecast_margin), m.at_loss ? `${m.at_loss} heading for a loss` : "On all open projects", m.at_loss > 0],
    ])}
    ${urgent.length > 0 && html`<div class="grid-3">${urgent.slice(0, 3).map((p) => card(p.name, alertList(p.alerts.filter((a) => a.level === "danger").slice(0, 3)), { note: p.customer_name, actions: button("Open", "open", { id: p.id }) }))}</div>`}
    ${card("Projects", table([
      ["Project", (p) => html`${button(p.name, "open", { id: p.id })}<span class="sub">${p.project_no}${p.customer_name && ` · ${p.customer_name}`}</span>`],
      ["Status", (p) => badge(p.status)],
      ["Progress", (p) => progressCell(p.progress_pct)],
      ["Finish by", (p) => html`${date(p.end_date)}${isOpen(p) && p.end_date && html`<span class="sub">${dueNote(p.end_date)}</span>`}`],
      seesMoney() && ["Price", (p) => html`${p.contract_value ? rupees(p.contract_value) : "–"}<span class="sub">${methodName(p.billing_method)}</span>`, "num"],
      seesMoney() && ["Expected profit", (p) => (p.billing_method === "non_billable" ? "–" : html`<span class="${p.money.forecast_margin < 0 && "late"}">${rupees(p.money.forecast_margin)}</span><span class="sub">${p.money.forecast_margin_pct === null ? "" : `${pct(p.money.forecast_margin_pct)} of income`}</span>`), "num"],
      seesMoney() && ["To invoice", (p) => (p.money.ready_to_invoice >= 1 ? html`<b>${rupees(p.money.ready_to_invoice)}</b>` : "–"), "num"],
    ].filter(Boolean), projects, {
      search: "Find a project or customer", export: "Projects",
      empty: empty("No projects yet. Start one from a ready-made plan, then follow its work, cost and profit here.", plans() && html`<div class="actions" style="justify-content:center">${button("New project", "create", {}, "primary")}${button("Show me an example", "sample")}</div>`, "tasks"),
    }), { actions: projects.length > 0 && html`${bills() && button("Month end", "wip")}${plans() && button("New project", "create", {}, "primary")}` })}`);
  view.actions = {
    open: ({ id }) => view.go(projectScreen, { id }),
    create: () => newProject(view),
    sample: () => confirmAction("Add example projects?", "This adds four projects with a team, stock items, hours and invoices to this company, and posts them to your accounts. Use it to try things out, not in a company you already run.", "Add examples", () => view.post("/sample-data").then(view.reload)),
    wip: () => confirmAction("Update your accounts for unfinished work?", html`Work worth <b>${money(m.unbilled)}</b> is done but not invoiced, and <b>${money(m.advance)}</b> is invoiced ahead of the work. This puts both in your accounts as they stand today, so this month's profit is right. You can repeat it any time.`, "Update accounts", async () => {
      const r = await view.post("/wip");
      view.toast(r.updated.length ? `Accounts updated for ${r.updated.length} project${r.updated.length === 1 ? "" : "s"}` : "Accounts were already up to date");
    }),
  };
}

async function newProject(view) {
  let options = await view.get("/options");
  if (!options.templates.length) {
    await view.post("/setup");
    options = await view.get("/options");
  }
  const customer = options.customers.length
    ? { name: "customer_id", label: "Customer", type: "select", options: options.customers.map((c) => [c.id, c.name]), blank: "No customer, internal work" }
    : { name: "customer_name", label: "Customer" };
  openForm({
    title: "New project", submit: "Create project",
    fields: [
      { name: "name", label: "Project name", required: true, wide: true, placeholder: "Pump house at Baramati" }, customer,
      { name: "template_id", label: "Start from a ready-made plan", type: "select", options: options.templates.map((t) => [t.id, t.name]), blank: "Empty plan" },
      { name: "billing_method", label: "How the customer pays", type: "select", required: true, value: "milestone", options: METHODS },
      { name: "contract_value", label: "Agreed price before GST (₹)", type: "number", help: "Leave empty when you charge by the hour." },
      { name: "start_date", label: "Starts on", type: "date", required: true, value: today() }, { name: "end_date", label: "Finish by", type: "date", help: "Left empty, the plan's last day is used." },
      { name: "manager_id", label: "Managed by", type: "select", options: options.people.map((p) => [p.id, p.name]), blank: "Not decided" },
    ],
    onChange: (name, form) => {
      const chosen = name === "template_id" && options.templates.find((t) => t.id === form.querySelector("[name=template_id]").value);
      if (chosen) form.querySelector("[name=billing_method]").value = chosen.billing_method;
    },
    onSubmit: async (d) => {
      const chosen = options.templates.find((t) => t.id === d.template_id);
      const made = await view.post("/projects", { ...d, work_week: chosen?.work_week });
      view.go(projectScreen, { id: made.id });
    },
  });
}

