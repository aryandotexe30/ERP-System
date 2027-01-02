import { badge, button, card, confirmAction, date, dueNote, facts, figures, html, meter, openForm, rupees, statement, table } from "/js/ui.js";
import { GST_RATES } from "/js/india.js";
import { CATEGORIES, METHODS, alertList, bills, hrs, methodName, nameOf, pct, plans, sections, seesMoney, shortDate, withCleared } from "./shared.js";
import { projectsTab } from "./projects.js";
import { planSection } from "./plan.js";
import { scheduleSection } from "./schedule.js";
import { boardSection } from "./board.js";
import { projectHours } from "./hours.js";
import { costsSection, invoicesSection } from "./money.js";

const SECTIONS = [["overview", "Overview", overview], ["plan", "Plan", planSection], ["schedule", "Schedule", scheduleSection], ["board", "Board", boardSection], ["hours", "Hours", projectHours], ["costs", "Costs", costsSection], ["invoices", "Invoices", invoicesSection]];

/** args: { id, section }. The heading and section tabs stay, and each section draws below them. */
export async function projectScreen(view, args) {
  const p = await view.get(`/projects/${args.id}`);
  const list = SECTIONS.filter(([id]) => id !== "invoices" || (bills() && p.billing_method !== "non_billable"));
  const [current, , draw] = list.find(([id]) => id === args.section) || list[0];
  const live = !["completed", "cancelled"].includes(p.status);
  const head = html`<div class="row between wrap gap-12 mb-12">
      <div><h3>${p.name} ${badge(p.status)}</h3><div class="muted">${p.project_no}${p.customer_name && ` · ${p.customer_name}`}</div></div>
      <div class="actions">${button("← All projects", "back")}${plans() && live && button("Edit", "edit")}${plans() && button(p.status === "planned" ? "Start project" : "Change status", "status", {}, p.status === "planned" ? "primary" : "")}</div></div>
    ${sections(list, current)}`;
  const page = {
    p, live, write: plans() && live, reload: view.reload,
    show: (body) => {
      view.show(html`${head}${body}`);
      view.root.querySelector("[data-act=section].active")?.scrollIntoView({ block: "nearest", inline: "nearest" });
    },
    actions: (more) => { view.actions = { ...common, ...more }; },
    open: (section) => view.go(projectScreen, { id: p.id, section }),
  };
  const common = {
    back: () => view.go(projectsTab),
    section: ({ to }) => page.open(to),
    edit: () => editProject(view, p),
    status: () => changeStatus(view, p),
  };
  await draw(view, page);
}

async function overview(view, page) {
  const { p } = page;
  const m = p.money;
  const plan = p.plan;
  const paid = p.billing_method !== "non_billable";
  page.show(html`
    <div class="proj-figures">${figures([
      ["Work done", pct(plan.progress_pct), `${plan.tasks_done} of ${plan.tasks_total} tasks${plan.tasks_overdue ? `, ${plan.tasks_overdue} late` : ""}`, plan.tasks_overdue > 0],
      ["Finish by", p.end_date ? date(p.end_date) : "Not set", page.live && p.end_date ? dueNote(p.end_date) : ""],
      seesMoney() && paid && ["Profit so far", rupees(m.margin), m.margin_pct === null ? "Nothing earned yet" : `${pct(m.margin_pct)} of ${rupees(m.earned)} earned`, m.margin < 0],
      seesMoney() && ["Spent so far", rupees(m.cost), m.budget ? `of ${rupees(m.budget)} budget` : "No budget set", m.budget > 0 && m.cost > m.budget],
      ["Hours", hrs(plan.actual_hours), plan.est_hours ? `of ${hrs(plan.est_hours)} planned` : ""],
    ])}</div>
    <div class="grid-main"><div>
      ${p.alerts.length > 0 && card("Needs attention", alertList(p.alerts))}
      ${seesMoney() && paid && card("Profit", html`${statement([
        [p.billing_method === "time_materials" ? "Earned: hours and costs charged to the customer" : `Earned: ${pct(plan.progress_pct)} of the agreed price`, m.earned],
        ...m.budgets.filter((b) => b.spent).map((b) => [nameOf(CATEGORIES, b.category), -b.spent]),
        ["Profit so far", m.margin, "total"]])}
        <p class="mt-16">At the end you can expect about <b class="${m.forecast_margin < 0 ? "late" : ""}">${rupees(Math.abs(m.forecast_margin))}</b> ${m.forecast_margin < 0 ? "loss" : "profit"}: ${rupees(m.forecast_income)} income less ${rupees(m.forecast_cost)} cost.</p>
        <p class="muted small">Counts what is spent, the hours still planned at each person's cost, and budgets not used yet.</p>`)}
      ${!seesMoney() && !p.alerts.length && card("Next up", nextUp(plan))}</div>
    <div>
      ${seesMoney() && card("Budget", budgetBars(m, page.write), { actions: page.write && button(m.budget ? "Change" : "Set budget", "budget") })}
      ${seesMoney() && paid && card("Invoices", statement([["Agreed price", p.billing_method === "time_materials" ? 0 : p.contract_value], ["Invoiced, before GST", m.billed], ["Received, with GST", m.received], m.advance ? ["Invoiced ahead of the work", m.advance] : ["Done but not invoiced", m.unbilled], ["Customer owes, with GST", m.owed, "total"]].filter((l) => l[0] !== "Agreed price" || l[1])),
        { actions: bills() && button("Invoice", "section", { to: "invoices" }, m.ready_to_invoice >= 1 && p.status !== "planned" ? "primary" : "") })}
      ${card("Team", table([["Person", (a) => html`${a.person_name}<span class="sub">${a.role}</span>`], ["Booked", (a) => html`${hrs(a.hours_per_week)} a week<span class="sub">${shortDate(a.start_date)} to ${shortDate(a.end_date)}</span>`],
        ["", (a) => page.write && html`${button("Change", "rebook", { id: a.id })}${button("Remove", "unbook", { id: a.id })}`, "do"]], p.team, "Nobody is booked for whole weeks. People also count as busy for the tasks given to them."), { actions: page.write && button("Book someone", "book") })}
      ${card("Details", facts([["Paid", methodName(p.billing_method)], ["Managed by", p.manager_name], [p.source_kind === "quote" ? "From quote" : "From order", p.source_no], ["Started", date(p.start_date)], ["GST", paid && `${p.tax_rate}%, SAC ${p.sac_code}`], ["Working days", { 5: "Monday to Friday", 6: "Monday to Saturday", 7: "Every day" }[p.work_week]], ["Notes", p.description]]))}
    </div></div>`);
  page.actions({
    budget: () => openForm({
      title: "Budget", note: "What you expect to spend. You are warned when a part runs out.",
      fields: CATEGORIES.map(([id, label]) => ({ name: id, label: `${label} (₹)`, type: "number", value: m.budgets.find((b) => b.category === id).budget || "" })),
      onSubmit: (d) => view.put(`/projects/${p.id}`, { budgets: Object.fromEntries(CATEGORIES.map(([id]) => [id, d[id] || 0])) }).then(view.reload),
    }),
    book: () => bookForm(view, p),
    rebook: ({ id }) => bookForm(view, p, p.team.find((a) => a.id === id)),
    unbook: ({ id }) => confirmAction("Remove this booking?", "Hours already recorded stay.", "Remove", () => view.post(`/bookings/${id}/delete`).then(view.reload)),
  });
}

function nextUp(plan) {
  const next = plan.tasks.filter((t) => !t.is_summary && t.status !== "done").sort((a, b) => String(a.end_date || "9").localeCompare(String(b.end_date || "9"))).slice(0, 6);
  return table([["Task", (t) => t.name], ["For", (t) => t.assignee_name], ["Finish by", (t) => date(t.end_date)]], next, "Everything is done.");
}

function budgetBars(m, write) {
  const shown = m.budgets.filter((b) => b.budget || b.spent);
  if (!shown.length) return html`<p class="muted">${write ? "Set a budget to be warned before the money runs out." : "No budget set."}</p>`;
  return html`<div class="proj-budget">${shown.map((b) => html`<div class="${b.budget && b.spent > b.budget && "is-over"}"><div class="top"><span>${nameOf(CATEGORIES, b.category)}</span>
    <span class="num">${rupees(b.spent)}${b.budget ? html` <span class="muted">of ${rupees(b.budget)}</span>` : html` <span class="muted">no budget</span>`}</span></div>${meter(b.spent, b.budget || b.spent)}</div>`)}</div>`;
}

async function bookForm(view, p, old) {
  const { people } = await view.get("/options");
  const fields = [
    { name: "person_id", label: "Person", type: "select", required: true, options: people.map((x) => [x.id, `${x.name}${x.designation && `, ${x.designation}`}`]) }, { name: "role", label: "Role on this project" },
    { name: "hours_per_week", label: "Hours per week", type: "number", required: true, value: 24 },
    seesMoney() && { name: "bill_rate", label: "Customer pays per hour (₹)", type: "number", help: "Only if it differs from their usual rate." },
    { name: "start_date", label: "From", type: "date", required: true, value: p.start_date }, { name: "end_date", label: "To", type: "date", required: true, value: p.end_date || "" }].filter(Boolean);
  openForm({ title: old ? "Change booking" : "Book someone", fields, values: old || {}, onSubmit: (d) => (old ? view.put(`/bookings/${old.id}`, withCleared(fields, d)) : view.post(`/projects/${p.id}/bookings`, d)).then(view.reload) });
}

async function editProject(view, p) {
  const options = await view.get("/options");
  const locked = seesMoney() && p.money.billed > 0;
  const fields = [
    { name: "name", label: "Project name", required: true, wide: true },
    !locked && !p.source_id && (p.customer_id || options.customers.length ? { name: "customer_id", label: "Customer", type: "select", options: options.customers.map((c) => [c.id, c.name]) } : { name: "customer_name", label: "Customer" }),
    !locked && { name: "billing_method", label: "How the customer pays", type: "select", required: true, options: p.source_id ? METHODS.filter(([id]) => id !== "non_billable") : METHODS },
    seesMoney() && { name: "contract_value", label: "Agreed price before GST (₹)", type: "number" },
    { name: "start_date", label: "Starts on", type: "date", required: true }, { name: "end_date", label: "Finish by", type: "date" },
    { name: "manager_id", label: "Managed by", type: "select", options: options.people.map((x) => [x.id, x.name]), blank: "Not decided" },
    { name: "work_week", label: "Working days", type: "select", required: true, options: [["5", "Monday to Friday"], ["6", "Monday to Saturday"], ["7", "Every day"]] },
    { name: "tax_rate", label: "GST", type: "select", required: true, options: GST_RATES }, { name: "sac_code", label: "SAC code for invoices", help: "9954 for construction and installation, 9983 for professional services." },
    seesMoney() && { name: "markup_pct", label: "Added to costs charged on (%)", type: "number" }, { name: "description", label: "Notes", type: "textarea", wide: true }].filter(Boolean);
  openForm({ title: "Edit project", fields, values: p, onSubmit: (d) => view.put(`/projects/${p.id}`, withCleared(fields, d)).then(view.reload) });
}

function changeStatus(view, p) {
  if (p.status === "planned") {
    confirmAction("Start this project?", "Today's plan is kept as the original, so you can see later what slipped.", "Start project", () => view.post(`/projects/${p.id}/status`, { status: "active" }).then(view.reload));
    return;
  }
  openForm({
    title: "Change status", submit: "Change", fields: [{ name: "status", label: "The project is", type: "select", required: true, value: p.status, wide: true,
      options: [["active", "Running"], ["on_hold", "On hold"], ["completed", "Finished"], ["cancelled", "Cancelled"]] }],
    onSubmit: (d) => view.post(`/projects/${p.id}/status`, d).then(view.reload),
  });
}

