import { badge, button, date, html, openForm, qty, table, words } from "./kit.js";
import { SEVERITIES, fact, itemCell, itemOptions, today, when } from "./shared.js";
import { capaScreen, startCapa } from "./capas.js";
import { ncrScreen } from "./ncrs.js";
import { batchScreen } from "./certificates.js";

const RESOLUTIONS = [["replaced", "Goods replaced"], ["refunded", "Money refunded"], ["repaired", "Repaired"], ["explained", "Explained to the customer"], ["not_accepted", "Not accepted"]];
const state = (c) => html`${badge(c.status)} ${c.overdue && badge("overdue")}`;

export async function complaintsTab(view) {
  const { complaints } = await view.get("/complaints");
  view.show(html`<div class="card"><div class="row between mb-12"><h3>Customer complaints</h3>${button("Record a complaint", "create", {}, "primary")}</div>
    ${table([["Number", (c) => button(c.complaint_no, "view", { id: c.id })], ["Customer", (c) => c.customer_name], ["Complaint", (c) => c.subject], ["Item", itemCell], ["Batch", (c) => c.batch_no || ""],
      ["Received", (c) => date(c.received_on)], ["Answer by", (c) => date(c.respond_by)], ["Severity", (c) => badge(c.severity)], ["Status", state]], complaints, "No complaints recorded.")}</div>`);
  view.actions = {
    view: ({ id }) => view.go(complaintScreen, id),
    create: async () => {
      const options = await view.get("/options");
      openForm({
        title: "Record a complaint", note: "Without a date, a critical complaint is due for an answer in 2 days, a major one in 7 and a minor one in 14.",
        fields: [
          { name: "customer_id", label: "Customer", type: "select", options: options.customers.map((c) => [c.id, c.name]), blank: "Not in the list" }, { name: "customer_name", label: "Or type a name" },
          { name: "subject", label: "What is the complaint", required: true }, { name: "severity", label: "Severity", type: "select", required: true, value: "major", options: SEVERITIES },
          { name: "item_id", label: "Item", type: "select", options: itemOptions(options), blank: "Not about an item" }, { name: "batch_no", label: "Batch number" }, { name: "qty", label: "Quantity affected", type: "number" },
          { name: "ref_no", label: "Order or invoice number" }, { name: "received_on", label: "Received on", type: "date", value: today() }, { name: "respond_by", label: "Answer by", type: "date" }, { name: "description", label: "Details", type: "textarea" }],
        onSubmit: async (d) => view.go(complaintScreen, (await view.post("/complaints", d)).id),
      });
    },
  };
}

export async function complaintScreen(view, id) {
  const c = await view.get(`/complaints/${id}`);
  view.show(html`<div class="card">
      <div class="row between wrap gap-12"><h3>${c.complaint_no} · ${c.subject}</h3><div>${badge(c.severity)} ${state(c)}</div></div>
      <div class="facts">${fact("Customer", c.customer_name)}${fact("Item", c.item_id && itemCell(c))}${fact("Batch", c.batch_no)}${fact("Quantity", c.qty ? `${qty(c.qty)} ${c.uom}` : "")}${fact("Order or invoice", c.ref_no)}${fact("Received", date(c.received_on))}${fact("Answer by", date(c.respond_by))}</div>
      ${c.description && html`<p class="small mb-12">${c.description}</p>`}
      <div class="actions">${button("← All complaints", "back")}${c.status === "open" && button("Resolve", "resolve", {}, "primary")}${c.item_id && c.batch_no && button("Batch history", "batch")}
        ${c.ncrs.length ? c.ncrs.map((n) => button(`Open ${n.ncr_no}`, "ncr", { id: n.id })) : button("Report as a defect", "raise")}
        ${c.capas.length ? c.capas.map((x) => button(`Open ${x.capa_no}`, "capa", { id: x.id })) : button("Start corrective action", "startCapa")}</div></div>
    ${c.status === "resolved" && html`<div class="card"><h3>Resolved: ${words(c.resolution)}</h3><p class="small">${c.findings}</p><p class="small">${c.resolution_note}</p><p class="muted small">${c.resolved_by_name}, ${when(c.resolved_at)}</p></div>`}`);
  view.actions = {
    back: () => view.go(complaintsTab),
    batch: () => view.jump("certificates", batchScreen, { item_id: c.item_id, batch_no: c.batch_no }),
    ncr: ({ id: ncr }) => view.jump("ncrs", ncrScreen, ncr),
    raise: async () => view.jump("ncrs", ncrScreen, (await view.post(`/complaints/${id}/ncr`)).id),
    capa: ({ id: capa }) => view.jump("capas", capaScreen, capa),
    startCapa: () => startCapa(view, "complaint", id, c.subject, c.description || c.subject),
    resolve: () => openForm({ title: `Resolve ${c.complaint_no}`, submit: "Resolve", fields: [{ name: "findings", label: "What was found", type: "textarea", required: true },
      { name: "resolution", label: "Outcome", type: "select", required: true, options: RESOLUTIONS }, { name: "resolution_note", label: "What the customer was told", type: "textarea" }], onSubmit: (d) => view.post(`/complaints/${id}/resolve`, d).then(view.reload) }),
  };
}
