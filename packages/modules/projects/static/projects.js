import { badge, button, card, confirmAction, date, dueNote, empty, figures, html, meter, money, openForm, rupees, table, today } from "/js/ui.js";
import { api, can, state } from "/js/api.js";
import { GSTIN, GST_RATES, STATES } from "/js/india.js";
import { nextCode } from "/js/order_lines.js";
import { METHODS, alertList, bills, methodName, pct, plans, seesMoney } from "./shared.js";
import { projectScreen } from "./project.js";

const isOpen = (p) => !["completed", "cancelled"].includes(p.status);
export const progressCell = (value) => html`<div class="proj-progress">${meter(value, 100)}<span class="num">${pct(value)}</span></div>`;

/** Sales links here with ?order= or ?quote=. Open the project that took it, or a new one filled in from it. */
async function fromSales(view) {
  const kind = ["order", "quote"].find((k) => view.query[k]);
  if (!kind || !plans()) return false;
  const id = view.query[kind];
  delete view.query[kind]; // once, not on every redraw
  history.replaceState(null, "", "#/module/projects");
  const source = await view.get(`/sales-source?${new URLSearchParams({ kind, id })}`);
  if (source.project_id) {
    await view.go(projectScreen, { id: source.project_id });
    return true;
  }
  if (source.blocked) view.toast(source.blocked, "error");
  else await newProject(view, source);
  return false;
}

export async function projectsTab(view) {
  const s = await view.get("/summary");
  const projects = [...s.projects.filter(isOpen), ...s.projects.filter((p) => !isOpen(p))];
  const m = s.money;
  const urgent = projects.filter((p) => p.alerts.some((a) => a.level === "danger"));
  view.show(html`
    ${projects.length > 0 && seesMoney() && figures([
      ["Running projects", s.active, s.late ? `${s.late} running late` : "All on time", s.late > 0],
      ["Ready to invoice", rupees(m.ready_to_invoice), "Finished and not billed yet"],
      ["Customers owe", rupees(m.owed), "On project invoices"],
      ["Expected profit", rupees(m.forecast_margin), m.at_loss ? `${m.at_loss} heading for a loss` : "On all open projects", m.at_loss > 0],
    ])}
    ${urgent.length > 0 && html`<div class="grid-3">${urgent.slice(0, 3).map((p) => card(p.name, alertList(p.alerts.filter((a) => a.level === "danger").slice(0, 3)), { note: p.customer_name, actions: button("Open", "open", { id: p.id }) }))}</div>`}
    ${card("Projects", table([
      ["Project", (p) => html`<button type="button" class="link" data-act="open" data-args="${JSON.stringify({ id: p.id })}">${p.name}</button><span class="sub">${p.project_no}${p.customer_name && ` · ${p.customer_name}`}</span>`],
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
    open: ({ id }) => { window.scrollTo(0, 0); return view.go(projectScreen, { id }); },
    create: () => newProject(view),
    sample: () => confirmAction("Add example projects?", "This adds four projects with a team, stock items, hours and invoices to this company, and posts them to your accounts. Use it to try things out, not in a company you already run.", "Add examples", () => view.post("/sample-data").then(view.reload)),
    wip: () => confirmAction("Update your accounts for unfinished work?", html`Work worth <b>${money(m.unbilled)}</b> is done but not invoiced, and <b>${money(m.advance)}</b> is invoiced ahead of the work. This puts both in your accounts as they stand today, so this month's profit is right. You can repeat it any time.`, "Update accounts", async () => {
      const r = await view.post("/wip");
      view.toast(r.updated.length ? `Accounts updated for ${r.updated.length} project${r.updated.length === 1 ? "" : "s"}` : "Accounts were already up to date");
    }),
  };
  await fromSales(view);
}

async function newProject(view, source) {
  let options = await view.get("/options");
  if (!options.templates.length) {
    await view.post("/setup");
    options = await view.get("/options");
  }
  // With the Sales module, a new customer is saved there, so its GSTIN and state decide the tax on every invoice.
  const adds = !source && can("sales.write") && state.bootstrap.nav_items.some((n) => n.module_id === "sales_crm_pos");
  const choose = adds || options.customers.length;
  const customer = source ? [{ name: "tax_rate", label: "GST on the invoices", type: "select", required: true, value: source.tax_rate ?? undefined, options: GST_RATES, help: source.tax_rate === null ? "The items have different rates. Choose the one for the whole job." : "" }]
    : choose
    ? [{ name: "customer_id", label: "Customer", type: "select", options: [...(adds ? [["new", "Add a new customer"]] : []), ...options.customers.map((c) => [c.id, c.name])], blank: "No customer, internal work" },
      ...(adds ? [{ name: "new_name", label: "New customer's business name", wide: true }, { name: "gstin", label: "Their GSTIN, if they have one", ...GSTIN }, { name: "state_code", label: "Their state", type: "select", required: true, value: state.bootstrap.company.state_code || "27", options: STATES, help: "Decides CGST and SGST, or IGST." }] : [])]
    : [{ name: "customer_name", label: "Customer" }];
  const showNew = (form) => ["new_name", "gstin", "state_code"].forEach((n) => { form.querySelector(`[name=${n}]`).closest("label").style.display = form.querySelector("[name=customer_id]").value === "new" ? "" : "none"; });
  const dialog = openForm({
    title: source ? `Project from ${source.number}` : "New project", submit: "Create project",
    note: source && `For ${source.customer_name}. The project will bill this ${source.kind}, so it can't also be ${source.kind === "order" ? "delivered and invoiced as an order. Stock set aside for it is freed, and production planning stops counting it" : "turned into an order"}.`,
    fields: [
      { name: "name", label: "Project name", required: true, wide: true, placeholder: "Pump house at Baramati", value: source?.items[0] }, ...customer,
      { name: "template_id", label: "Start from a ready-made plan", type: "select", options: options.templates.map((t) => [t.id, t.name]), blank: "Empty plan" },
      { name: "billing_method", label: "How the customer pays", type: "select", required: true, value: "milestone", options: source ? METHODS.filter(([id]) => id !== "non_billable") : METHODS },
      { name: "contract_value", label: "Agreed price before GST (₹)", type: "number", value: source?.subtotal, help: "Leave empty when you charge by the hour." },
      { name: "start_date", label: "Starts on", type: "date", required: true, value: today() }, { name: "end_date", label: "Finish by", type: "date", help: "Left empty, the plan's last day is used." },
      { name: "manager_id", label: "Managed by", type: "select", options: options.people.map((p) => [p.id, p.name]), blank: "Not decided" },
    ],
    onChange: (name, form) => {
      const chosen = name === "template_id" && options.templates.find((t) => t.id === form.querySelector("[name=template_id]").value);
      if (chosen) form.querySelector("[name=billing_method]").value = chosen.billing_method;
      if (name === "customer_id" && adds) showNew(form);
      const code = name === "gstin" && form.querySelector("[name=gstin]").value.trim().slice(0, 2);
      if (code && STATES.some(([id]) => id === code)) form.querySelector("[name=state_code]").value = code;
    },
    onSubmit: async ({ new_name, gstin, state_code, ...d }) => {
      if (d.customer_id === "new") {
        if (!new_name) throw new Error("Enter the new customer's business name.");
        const { customers } = await api("/api/v1/sales/customers");
        const added = await api("/api/v1/sales/customers", { method: "POST", body: JSON.stringify({ name: new_name, code: nextCode("CUST", customers), state_code, gstin: (gstin || "").toUpperCase() }) });
        d.customer_id = added.id;
        // Kept in the list, so a second try after an error does not add the customer twice.
        const list = dialog.querySelector("[name=customer_id]");
        list.add(new Option(added.name, added.id));
        list.value = added.id;
        showNew(dialog);
      }
      const chosen = options.templates.find((t) => t.id === d.template_id);
      const made = await view.post("/projects", { ...d, work_week: chosen?.work_week, ...(source && { source_kind: source.kind, source_id: source.id, description: source.customer_po_no && `Customer's PO ${source.customer_po_no}` }) });
      view.go(projectScreen, { id: made.id });
    },
  });
  if (adds) showNew(dialog);
}
