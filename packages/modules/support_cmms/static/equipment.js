import { can } from "/js/api.js";
import { button, card, columnChart, confirmAction, date, dateTime, empty, facts, html, openForm, qty, rupees, table } from "/js/ui.js";
import { contractScreen, newContract } from "./contracts.js";
import { jobScreen, newJob } from "./jobs.js";
import { newPlan, planEvery } from "./plans.js";
import { JOB_KINDS, callLink, coverText, customerOptions, dueCell, hours, itemOptions, link, mapLink, named, reading, soon, tag, two } from "./shared.js";
import { newTicket, ticketScreen } from "./tickets.js";

export async function equipmentTab(view, kind = "customer") {
  const [{ assets }, o] = await Promise.all([view.get(`/assets?kind=${kind}`), view.get("/options")]);
  const plant = kind === "plant";
  view.show(card(plant ? "Your own machines" : "Equipment at customers", table([
    ["Equipment", (a) => two(link(a.name, "open", { id: a.id }), a.asset_no)], ["Serial", (a) => a.serial_no || (plant ? "" : html`<span class="muted">Not entered</span>`)],
    plant ? ["Important", (a) => (a.is_critical ? "Production stops without it" : "")] : ["Customer", (a) => two(a.customer_name, a.site_address)],
    plant ? ["Bought", (a) => date(a.installed_on)] : ["Cover", (a) => two(tag(a.cover.kind), a.cover.until && html`until ${date(a.cover.until)}${soon(a.cover.until, 60) && html` <span class="late">ending</span>`}`)],
    ["Status", (a) => html`${tag(a.status)}${a.open_job && html` <span class="muted small">job open</span>`}`],
  ], assets, {
    empty: empty(plant ? "No machines yet. Add yours to plan their maintenance and record every stoppage." : "No equipment yet. Add the units you have sold or look after, and you can see their warranty in seconds.", "", "wrench"),
    search: "Serial number, customer or name", export: plant ? "Own machines" : "Customer equipment",
  }), {
    note: plant ? "" : "Items with a warranty are added here when you deliver them.",
    actions: html`${button(plant ? "Customers' equipment" : "Your own machines", "kind")}${plant && can("cmms.write") && o.machines > 0 && button("Bring in shop floor machines", "machines")}${can("cmms.write") && button(plant ? "Add machine" : "Add equipment", "create", {}, "primary")}`,
  }));
  view.actions = {
    open: ({ id }) => view.go(assetScreen, id), kind: () => view.go(equipmentTab, plant ? "customer" : "plant"), create: () => assetForm(view, kind),
    machines: async () => { const { added } = await view.post("/assets/import-machines"); view.toast(added ? `${added} machines added` : "Every machine is already here"); view.reload(); },
  };
}

async function assetForm(view, kind, asset = null) {
  const o = await view.get("/options");
  const plant = kind === "plant";
  openForm({
    title: asset ? `Change ${asset.name}` : plant ? "Add a machine" : "Add equipment", values: asset || {},
    fields: [
      ...(plant ? [] : [{ name: "customer_id", label: "Customer", type: "select", options: customerOptions(o), blank: "Not in the list" }, { name: "customer_name", label: "Name, if not in the list" }, { name: "item_id", label: "Which item is it?", type: "select", options: itemOptions(o), blank: "Not one of our items", help: "Its usual warranty is filled in" }]),
      { name: "name", label: plant ? "Machine" : "Name", required: plant, placeholder: plant ? "CNC lathe 2" : "Left empty, the item's name" },
      asset || plant ? { name: "serial_no", label: "Serial number" } : { name: "serial_nos", label: "Serial numbers", type: "textarea", help: "One per line adds one unit each" },
      { name: "installed_on", label: plant ? "Bought on" : "Installed on", type: "date" },
      ...(plant ? [{ name: "is_critical", label: "Production stops without it", type: "checkbox" }] : [{ name: "warranty_start", label: "Warranty from", type: "date" }, { name: "warranty_end", label: "Warranty until", type: "date", help: "Left empty, the item's usual warranty" }, { name: "contact_name", label: "Contact at the site" }, { name: "contact_phone", label: "Phone", type: "tel" }]),
      { name: "site_address", label: plant ? "Where it stands" : "Site address", wide: true }, { name: "notes", label: "Notes", type: "textarea", wide: true }],
    onSubmit: async (d) => {
      if (asset) {
        const blank = Object.fromEntries(["customer_id", "customer_name", "item_id", "serial_no", "installed_on", "warranty_start", "warranty_end", "contact_name", "contact_phone", "site_address", "notes"].map((k) => [k, ""]));
        await view.put(`/assets/${asset.id}`, { ...blank, ...d });
        view.reload();
      } else {
        const made = await view.post("/assets", { kind, ...d });
        view.toast(made.added > 1 ? `${made.added} units added` : `${made.asset_no} added`);
        view.go(made.added > 1 ? equipmentTab : assetScreen, made.added > 1 ? kind : made.id);
      }
    },
  });
}

const limits = (p) => [p.min_value !== null && `at least ${qty(p.min_value)}`, p.max_value !== null && `at most ${qty(p.max_value)}`].filter(Boolean).join(", ");
function outlook(p) {
  const o = p.outlook;
  if (o.state === "limit") return html`<span class="late">Outside the limit</span>`;
  if (o.state === "trend") return html`<span class="late">Heading for the limit, about ${o.days} days left</span>`;
  if (o.state === "no_reading") return "No reading yet";
  return p.kind === "meter" ? (o.per_day ? `About ${qty(Math.round(o.per_day * 10) / 10)} ${p.unit} a day` : "Enter a second reading to see how fast it runs") : "Within limits";
}

export async function assetScreen(view, id) {
  const a = await view.get(`/assets/${id}`);
  const plant = a.kind === "plant";
  const live = a.status !== "retired";
  const manages = can("cmms.write") && live;
  view.show(html`<div class="grid-main"><div>
    ${card(a.name, html`<div class="actions mb-12">${tag(a.status)}${!plant && tag(a.cover.kind)}</div>${!plant && html`<p class="mb-12">${coverText(a.cover)}</p>`}
      <div class="actions">${live && can("cmms.ticket") && !plant && button("New ticket", "ticket", {}, "primary")}${live && can("cmms.ticket") && button(plant ? "Report a breakdown" : "New job", "job", {}, plant ? "primary" : "")}
      ${manages && !plant && a.customer_id && ["none", "warranty"].includes(a.cover.kind) && button("Offer a contract", "offer")}${manages && button("Change", "edit")}${manages && button("Retire", "retire")}</div>`,
    { note: [a.asset_no, a.serial_no && `serial ${a.serial_no}`].filter(Boolean).join(" · "), actions: button("← All equipment", "back") })}
    ${card("History", table([["Date", (j) => date(j.completed_at || j.created_at)], ["Job", (j) => two(link(j.job_no, "openJob", { id: j.id }), named(JOB_KINDS, j.kind))], ["What", (j) => two(j.title, j.work_done)], ["Technician", (j) => j.assigned_name], ["Status", (j) => tag(j.status)]], a.jobs, "No jobs yet. Every visit and repair is kept here for the life of the machine."))}
    ${a.tickets.length > 0 && card("Tickets", table([["Ticket", (t) => button(t.ticket_no, "openTicket", { id: t.id })], ["Problem", (t) => t.subject], ["Date", (t) => date(t.created_at)], ["Status", (t) => tag(t.status)]], a.tickets))}</div>
  <div>${card("Details", facts([["Item", a.item_name], ["Customer", a.customer_name], ["Contact", a.contact_name], ["Phone", callLink(a.contact_phone)], [plant ? "Where" : "Site", a.site_address && (plant ? a.site_address : mapLink(a.site_address, a.site_address))], [plant ? "Bought" : "Installed", date(a.installed_on)], ["Warranty", a.warranty_end && `${date(a.warranty_start)} to ${date(a.warranty_end)}`], ["Notes", a.notes]]))}
    ${card("So far", facts([["Breakdowns", String(a.totals.breakdowns)], ["Stopped for", a.totals.downtime_minutes ? hours(a.totals.downtime_minutes) : "–"], "parts_cost" in a.totals && ["Spent on it", rupees(a.totals.parts_cost + a.totals.labour_cost)]].filter(Boolean)))}
    ${card("Readings", html`${a.points.length ? a.points.map((p) => html`<div class="mb-12"><div class="row between gap-6"><b>${p.name}</b>${live && can("cmms.work") && button("Enter", "read", { id: p.id })}</div>
        <div>${p.last_value === null ? "" : `${reading(p.last_value, p.unit)} on ${date(p.last_read_at)}`}</div><div class="muted small">${outlook(p)}${p.kind === "condition" && ` · ${limits(p)} ${p.unit}`}</div>
        ${p.readings.length > 2 && columnChart(p.readings.slice(-10).map((r) => ({ label: new Date(r.read_at).toLocaleDateString("en-IN", { day: "numeric", month: "short" }), value: r.value, tip: `${dateTime(r.read_at)}: ${reading(r.value, p.unit)}` })), (v) => qty(v))}</div>`) : html`<p class="muted">Record hours run, temperature or vibration. A service falls due by hours, and a bad trend opens a job before the machine fails.</p>`}`, { actions: manages && button("Add a reading", "point") })}
    ${card("Maintenance", table([["What", (p) => two(p.name, planEvery(p))], ["Next", (p) => (p.status === "active" ? dueCell(p.next_due_on) || "By meter" : tag(p.status))]], a.plans, "No schedule yet."), { actions: manages && button("Add schedule", "plan") })}
    ${a.contracts.length > 0 && card("Contracts", table([["Contract", (c) => button(c.contract_no, "contract", { id: c.id })], ["Until", (c) => date(c.end_on)], ["Status", (c) => tag(c.state)]], a.contracts))}</div></div>`);
  view.actions = {
    back: () => view.go(equipmentTab, a.kind), edit: () => assetForm(view, a.kind, a), openJob: ({ id: j }) => view.jump("jobs", jobScreen, j), openTicket: ({ id: t }) => view.jump("tickets", ticketScreen, t), contract: ({ id: c }) => view.jump("contracts", contractScreen, c),
    ticket: () => newTicket(view, { asset_id: id, customer_id: a.customer_id, customer_name: a.customer_id ? "" : a.customer_name, contact_name: a.contact_name, contact_phone: a.contact_phone }), job: () => newJob(view, { asset_id: id, is_stopped: plant }),
    offer: () => newContract(view, { customer_id: a.customer_id, asset_ids: [id] }), plan: () => newPlan(view, { asset_id: id }),
    retire: () => confirmAction(`Retire ${a.name}?`, "Its history stays. Its maintenance schedules end, and it no longer appears in the lists to choose from.", "Retire", () => view.post(`/assets/${id}/retire`).then(view.reload)),
    read: ({ id: point }) => { const p = a.points.find((x) => x.id === point); openForm({ title: p.name, submit: "Save reading", fields: [{ name: "value", label: `Reading${p.unit ? ` in ${p.unit}` : ""}`, type: "number", signed: true, required: true, help: p.last_value === null ? "" : `Last time ${reading(p.last_value, p.unit)}` }],
      onSubmit: async (d) => { const { jobs } = await view.post(`/points/${point}/readings`, d); view.toast(jobs.length ? `Saved. ${jobs[0].job_no} was opened because of it.` : "Reading saved"); view.reload(); } }); },
    point: () => openForm({ title: "Add a reading", fields: [
      { name: "name", label: "What is measured", required: true, placeholder: "Bearing temperature" }, { name: "unit", label: "Unit", placeholder: "°C, mm/s or hours" },
      { name: "kind", label: "Kind", type: "select", required: true, value: "condition", options: [["condition", "Condition, must stay within limits"], ["meter", "Meter, only counts up"]] }, { name: "horizon_days", label: "Warn this many days ahead", type: "number", value: 14 },
      { name: "min_value", label: "Lowest allowed", type: "number", signed: true, help: "For a condition" }, { name: "max_value", label: "Highest allowed", type: "number", signed: true, help: "For a condition" }], onSubmit: (d) => view.post(`/assets/${id}/points`, d).then(view.reload) }),
  };
}
