import { can } from "/js/api.js";
import { button, card, date, dueNote, empty, facts, html, money, openForm, openSheet, rupees, table, today } from "/js/ui.js";
import { assetScreen } from "./equipment.js";
import { jobScreen } from "./jobs.js";
import { COVERAGE, assetOptions, customerOptions, dueCell, letterhead, link, named, tag, two, whatsApp } from "./shared.js";

const VISITS = [[0, "No planned visits"], [1, "1"], [2, "2"], [3, "3"], [4, "4"], [6, "6"], [12, "12"]];
const BILLS = [[12, "Once a year, ahead"], [6, "Every 6 months"], [3, "Every 3 months"], [1, "Every month"]];

export async function contractsTab(view) {
  const { contracts } = await view.get("/contracts");
  view.show(card("Maintenance contracts", table([
    ["Contract", (c) => button(c.contract_no, "open", { id: c.id })], ["Customer", (c) => two(c.customer_name, `${c.units} ${c.units === 1 ? "unit" : "units"}`)], ["Covers", (c) => named(COVERAGE, c.coverage)],
    ["Ends", (c) => two(date(c.end_on), c.state === "active" && dueNote(c.end_on))], ...(can("cmms.write") ? [["Price", (c) => rupees(c.value), "num"]] : []), ["Status", (c) => html`${tag(c.state)}${c.needs_renewal ? html` <span class="late">Renew</span>` : c.renewed && html` <span class="muted small">renewed</span>`}`],
  ], contracts, { empty: empty("No contracts yet. A yearly contract brings steady income: you get the visits planned, the bills listed and a reminder before it ends.", "", "file"), search: "Find a contract", export: "Maintenance contracts" }),
  { actions: can("cmms.write") && button("New contract", "create", {}, "primary") }));
  view.actions = { open: ({ id }) => view.go(contractScreen, id), create: () => newContract(view) };
}

export async function newContract(view, values = {}, id = null) {
  const o = await view.get("/options");
  const mine = o.assets.filter((a) => a.customer_id);
  const owners = new Set(mine.map((a) => a.customer_id));
  if (!mine.length) throw new Error("Add the customer's equipment first. A contract covers units on the equipment list.");
  const units = (customer) => mine.filter((a) => a.customer_id === customer);
  const chosen = new Set(values.asset_ids || []);
  const box = (customer) => html`<b>Units it covers</b>${customer ? units(customer).map((a) => html`<label class="check"><input type="checkbox" data-unit="${a.id}" ${(!chosen.size || chosen.has(a.id)) && html`checked`}>${[a.name, a.serial_no || a.asset_no].join(" · ")}</label>`) : html`<p class="muted">Choose the customer first.</p>`}`;
  const dialog = openForm({
    title: id ? "Change the contract" : "New maintenance contract", submit: "Save draft", values: { coverage: "comprehensive", start_on: today(), tax_rate: 18, bill_months: 12, visits_per_year: 4, checklist: "Clean and inspect\nCheck for leaks and noise\nTest run", ...values },
    fields: [
      { name: "customer_id", label: "Customer", type: "select", required: true, options: customerOptions(o).filter(([c]) => owners.has(c)) }, { name: "coverage", label: "What it covers", type: "select", required: true, options: COVERAGE },
      { name: "start_on", label: "Starts on", type: "date", required: true }, { name: "end_on", label: "Ends on", type: "date", help: "Left empty, one year" },
      { name: "value", label: "Price for the whole contract, before GST", type: "number", required: true }, { name: "tax_rate", label: "GST %", type: "number", required: true },
      { name: "bill_months", label: "Bill the customer", type: "select", required: true, options: BILLS }, { name: "visits_per_year", label: "Planned visits a year, for each unit", type: "select", required: true, options: VISITS },
      { name: "policy_id", label: "Service promise", type: "select", options: o.policies.map((p) => [p.id, p.name]), blank: "The usual one" }, { name: "checklist", label: "Checks at each visit, one per line", type: "textarea", wide: true }, { name: "notes", label: "Notes", type: "textarea", wide: true }],
    onChange: (name, form) => { if (name === "customer_id") { chosen.clear(); form.querySelector("[data-units]").innerHTML = box(form.querySelector("[name=customer_id]").value); } },
    onSubmit: async (d) => {
      const asset_ids = [...dialog.querySelectorAll("[data-unit]:checked")].map((el) => el.dataset.unit);
      const c = await (id ? view.put(`/contracts/${id}`, { ...d, asset_ids }) : view.post("/contracts", { ...d, asset_ids }));
      view.jump("contracts", contractScreen, c.id);
    },
  });
  const holder = document.createElement("div");
  holder.dataset.units = "";
  holder.className = "mb-12";
  holder.innerHTML = box(values.customer_id);
  dialog.querySelector(".fields").after(holder);
}

export async function contractScreen(view, id) {
  const c = await view.get(`/contracts/${id}`);
  const manages = can("cmms.write");
  const running = ["active", "upcoming", "expired"].includes(c.state);
  const phone = c.assets.map((a) => a.contact_phone).find(Boolean);
  const offer = `Hello,\nyour maintenance contract ${c.contract_no} ${c.days_left < 0 ? "ended" : "ends"} on ${date(c.end_on)}. Shall we renew it${manages && c.value ? ` for ${rupees(c.value)} plus GST` : ""}? It covers ${named(COVERAGE, c.coverage).toLowerCase()} for ${c.assets.length} ${c.assets.length === 1 ? "unit" : "units"}.`;
  view.show(html`<div class="grid-main"><div>
    ${card(c.customer_name, html`<div class="actions mb-12">${tag(c.state)}${c.renewed && html`<span>Renewed as ${button(c.renewal.contract_no, "contract", { id: c.renewal.id })}</span>`}</div>
      ${c.needs_renewal && html`<div class="note">${c.days_left < 0 ? "This contract has ended." : "This contract ends soon."} Agree the new price with the customer, then renew it.</div>`}
      ${c.cancel_reason && html`<div class="note">Cancelled: ${c.cancel_reason}</div>`}
      ${c.state === "draft" && html`<p class="mb-12">A draft covers nothing yet. Start it when the customer agrees: the visits and bills are then planned.</p>`}
      <div class="actions">${can("cmms.approve") && c.state === "draft" && button("Customer agreed, start it", "activate", {}, "primary")}${manages && c.state === "draft" && button("Change", "edit")}
        ${manages && running && !c.renewed && c.state !== "upcoming" && button("Renew", "renew", {}, c.needs_renewal ? "primary" : "")}${c.needs_renewal && whatsApp(phone, offer, "Ask on WhatsApp")}${button("Print", "print")}${can("cmms.approve") && c.state !== "cancelled" && button("Cancel contract", "cancel")}</div>`, { note: c.contract_no, actions: button("← All contracts", "back") })}
    ${card("Units covered", table([["Unit", (a) => two(link(a.name, "asset", { id: a.id }), a.asset_no)], ["Serial", (a) => a.serial_no], ["Site", (a) => a.site_address]], c.assets))}
    ${c.bills.length > 0 && card("Bills", table([["Due", (b) => (b.status === "pending" ? dueCell(b.due_on) : date(b.due_on))], ...(manages ? [["Before GST", (b) => money(b.amount), "num"]] : []), ["Bill", (b) => b.invoice_no || tag(b.status)], ["", (b) => manages && b.status === "pending" && button("Create bill", "bill", { id: b.id }, b.due_on <= today() ? "primary" : ""), "do"]], c.bills))}
    ${card("Visits and jobs", html`${table([["Job", (j) => button(j.job_no, "job", { id: j.id })], ["What", (j) => j.title], ["Date", (j) => date(j.completed_at || j.scheduled_on || j.due_on || j.created_at)], ["Status", (j) => tag(j.status)]], c.jobs, "No visits yet. Each opens by itself a week before it is due.")}
      ${c.plans.some((p) => p.status === "active") && html`<p class="muted small mt-12">Next planned visit: ${date(c.plans.filter((p) => p.status === "active").map((p) => p.next_due_on).sort()[0])}</p>`}`)}</div>
  <div>${card("Terms", facts([["Covers", named(COVERAGE, c.coverage)], ["From", date(c.start_on)], ["Until", date(c.end_on)], ["Price", manages && money(c.value)], ["GST", `${c.tax_rate}%`], ["Billed", (BILLS.find(([m]) => m === c.bill_months) || [])[1]], ["Visits a year", c.visits_per_year || "None planned"], ["Service promise", c.policy_name || "The usual one"], ["Notes", c.notes]]))}
    ${"service_cost" in c && running && card("Is it paying off?", facts([["Price", money(c.value)], ["Spent on service so far", money(c.service_cost)], ["Left", html`<b class="${c.value < c.service_cost && "late"}">${money(c.value - c.service_cost)}</b>`]]))}</div></div>`);
  view.actions = {
    back: () => view.go(contractsTab), contract: ({ id: other }) => view.go(contractScreen, other), asset: ({ id: a }) => view.jump("equipment", assetScreen, a), job: ({ id: j }) => view.jump("jobs", jobScreen, j),
    activate: async () => { await view.post(`/contracts/${id}/activate`); view.toast(`${c.contract_no} started`); view.reload(); },
    edit: () => newContract(view, { ...c, checklist: c.checklist.join("\n"), asset_ids: c.assets.map((a) => a.id) }, id),
    renew: () => openForm({ title: `Renew ${c.contract_no}`, note: "Makes a draft for the next year with the same units and terms.", submit: "Make the draft", values: c, fields: [{ name: "value", label: "New price, before GST", type: "number", required: true }],
      live: (d) => c.value > 0 && d.value && Number(d.value) !== c.value && `${Math.abs(((d.value - c.value) / c.value) * 100).toFixed(1)}% ${d.value > c.value ? "more" : "less"} than last time`, onSubmit: async (d) => view.go(contractScreen, (await view.post(`/contracts/${id}/renew`, d)).id) }),
    cancel: () => openForm({ title: `Cancel ${c.contract_no}?`, note: "Cover, planned visits and coming bills stop. Bills already sent stay.", submit: "Cancel contract", fields: [{ name: "reason", label: "Reason", required: true, wide: true }], onSubmit: (d) => view.post(`/contracts/${id}/cancel`, d).then(view.reload) }),
    bill: async ({ id: b }) => { const done = await view.post(`/contract-bills/${b}/invoice`); view.toast(`Bill ${done.bills.find((x) => x.id === b).invoice_no} created`); view.reload(); },
    print: async () => {
      const { company } = await view.api("/api/v1/core/bootstrap");
      openSheet(html`${letterhead(company, "Maintenance contract", c.contract_no, `${date(c.start_on)} to ${date(c.end_on)}`)}
        <p class="mt-12">For <b>${c.customer_name}</b></p>
        <table class="mt-12"><tbody>${[["Covers", named(COVERAGE, c.coverage)], manages && ["Price", `${money(c.value)} plus ${c.tax_rate}% GST`], ["Billing", (BILLS.find(([m]) => m === c.bill_months) || [])[1]], ["Planned visits", c.visits_per_year ? `${c.visits_per_year} a year for each unit` : "None"], c.notes && ["Notes", c.notes]].filter(Boolean).map(([k, v]) => html`<tr><td style="width:32%"><b>${k}</b></td><td>${v}</td></tr>`)}</tbody></table>
        <table class="mt-16"><thead><tr><th>Unit</th><th>Serial number</th><th>Site</th></tr></thead><tbody>${c.assets.map((a) => html`<tr><td>${a.name}</td><td>${a.serial_no}</td><td>${a.site_address}</td></tr>`)}</tbody></table>
        ${c.checklist.length > 0 && html`<p class="mt-16"><b>At each visit:</b> ${c.checklist.join(", ")}</p>`}
        <div class="row between mt-16" style="padding-top:48px"><span>For ${company.name}</span><span>For ${c.customer_name}</span></div>`);
    },
  };
}
