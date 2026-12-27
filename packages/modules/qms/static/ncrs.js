import { badge, button, html, money, openForm, qty, table, words } from "./kit.js";
import { SEVERITIES, fact, gateName, itemCell, itemOptions, stores, when } from "./shared.js";
import { inspectionScreen } from "./inspections.js";
import { capaScreen, startCapa } from "./capas.js";

export async function ncrsTab(view) {
  const { ncrs } = await view.get("/ncrs");
  view.show(html`<div class="card"><div class="row between mb-12"><h3>Non-conformance reports</h3>${button("Report a problem", "create", {}, "primary")}</div>
    ${table([
      ["Report", (n) => button(n.ncr_no, "view", { id: n.id })], ["Defect", (n) => n.defect], ["Item", itemCell], ["Batch", (n) => n.batch_no || ""],
      ["Quantity", (n) => (n.item_id ? html`${qty(n.qty)} ${n.uom}` : ""), "num"], ["From", (n) => html`${n.ref_no}${n.party_name && html`<div class="muted small">${n.party_name}</div>`}`],
      ["Severity", (n) => badge(n.severity)], ["Outcome", (n) => words(n.disposition)], ["Status", (n) => badge(n.status)],
    ], ncrs, "No problems reported. A rejected inspection opens a report by itself.")}</div>`);
  view.actions = {
    view: ({ id }) => view.go(ncrScreen, id),
    create: async () => {
      const options = await view.get("/options");
      openForm({
        title: "Report a problem", submit: "Report",
        fields: [
          { name: "defect", label: "What is wrong", required: true }, { name: "severity", label: "Severity", type: "select", required: true, value: "major", options: SEVERITIES },
          { name: "item_id", label: "Item", type: "select", options: itemOptions(options), blank: "Not about an item" }, { name: "qty", label: "Quantity", type: "number" },
          { name: "batch_no", label: "Batch number" }, { name: "warehouse_id", label: "Warehouse", type: "select", options: stores(options), blank: "Main" },
          { name: "ref_no", label: "Reference" }, { name: "quarantine", label: "Move these units to quarantine", type: "checkbox" },
          { name: "description", label: "Details", type: "textarea" },
        ],
        onSubmit: async (d) => view.go(ncrScreen, (await view.post("/ncrs", d)).id),
      });
    },
  };
}

export async function ncrScreen(view, id) {
  const n = await view.get(`/ncrs/${id}`);
  view.show(html`<div class="card">
    <div class="row between wrap gap-12"><div><h3>${n.ncr_no} · ${n.defect}</h3><div class="muted small">Raised by ${n.created_by_name}, ${when(n.created_at)}</div></div><div>${badge(n.severity)} ${badge(n.status)}</div></div>
    <div class="qms-facts">${fact("Item", n.item_id && itemCell(n))}${fact("Quantity", n.item_id && `${qty(n.qty)} ${n.uom}`)}${fact("In quarantine", n.held_qty ? qty(n.held_qty) : "")}${fact("Batch", n.batch_no)}
      ${fact("Gate", gateName(n.gate))}${fact("From", n.ref_no)}${fact(n.party_type === "customer" ? "Customer" : "Supplier", n.party_name)}</div>
    ${n.batch_blocked && n.status !== "closed" ? html`<p class="small mb-12">The whole batch is blocked in Inventory.</p>` : ""}
    ${n.description && html`<p class="small mb-12">${n.description}</p>`}
    <div class="qms-actions">${button("← All reports", "back")}${n.insp_no && button(`Open ${n.insp_no}`, "inspection", { id: n.inspection_id })}${n.status === "open" && button("Settle", "decide", {}, "primary")}
      ${n.reinspections.map((r) => button(`Open re-inspection ${r.insp_no}`, "inspection", { id: r.id }))}
      ${n.capas.length ? n.capas.map((c) => button(`Open ${c.capa_no}`, "capa", { id: c.id })) : button("Start corrective action", "startCapa")}</div></div>
    ${n.disposition && html`<div class="card"><h3>Outcome: ${words(n.disposition)}</h3><p class="small">${n.disposition_note}</p>
      <div class="qms-facts">${fact("Decided by", n.decided_by_name)}${fact("When", when(n.decided_at))}${fact("Loss booked", n.loss_value ? money(n.loss_value) : "")}</div></div>`}`);
  view.actions = {
    back: () => view.go(ncrsTab),
    inspection: ({ id: insp }) => view.jump("inspections", inspectionScreen, insp),
    capa: ({ id: capa }) => view.jump("capas", capaScreen, capa),
    startCapa: () => startCapa(view, "ncr", id, n.defect, n.description || n.defect),
    decide: () => openForm({
      title: `Settle ${n.ncr_no}`, submit: "Confirm",
      note: n.held_qty ? "Use as is returns the units to stock. Rework opens a new inspection. Returning or scrapping takes them out of stock and posts to the ledger." : "None of these units are in quarantine, so stock does not change.",
      fields: [
        { name: "disposition", label: "What happens to the units", type: "select", required: true, options: [["use_as_is", "Use as is"], ...(n.item_id ? [["rework", "Rework and inspect again"]] : []),
          ...(n.party_type === "vendor" && n.held_qty ? [["return_to_vendor", "Return to supplier"]] : []), ["scrap", "Scrap"]] },
        { name: "note", label: "Reason or instructions", type: "textarea" }],
      onSubmit: (d) => view.post(`/ncrs/${id}/decide`, d).then(view.reload),
    }),
  };
}
