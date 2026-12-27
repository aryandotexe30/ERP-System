import { badge, button, html, money, openForm, qty, table } from "./kit.js";

const itemCell = (r) => html`${r.item_name} <span class="muted small">${r.sku}</span>`;
const DIRECTIONS = { out: "Sent out", in: "Received", return: "Returned to us", loss: "Written off" };
const splitSerials = (d) => (d.serial_nos ? { ...d, serial_nos: d.serial_nos.split(",").map((s) => s.trim()).filter(Boolean) } : d);

export async function jobWorkTab(view) {
  const [{ orders }, { vendors, operations }, { materials: held }, { boms }] = await Promise.all([
    view.get("/subcontract/orders"), view.get("/subcontract/options"), view.get("/subcontract/reconciliation"), view.get("/boms")]);
  const makeable = new Map(boms.filter((b) => b.status === "active" && !b.is_phantom).map((b) => [b.item_id, `${b.sku} · ${b.item_name}`]));
  view.show(html`
    <div class="card"><div class="row between wrap gap-8 mb-12"><h3>Job work orders</h3><div class="mfg-actions">
      ${vendors.length ? html`${operations.length > 0 && button("Send out an operation", "operation")} ${makeable.size > 0 && button("New job work order", "create", {}, "primary")}` : html`<span class="muted small">Add a vendor in Procurement first</span>`}</div></div>
      ${table([["Order", (o) => button(o.sc_no, "view", { id: o.id })], ["Vendor", (o) => o.vendor_name], ["Item", itemCell], ["For", (o) => (o.order_type === "operation" ? "one operation" : "whole item")],
        ["Received", (o) => html`${qty(o.qty_received)} / ${qty(o.qty)} ${o.uom}`, "num"], ["Due", (o) => o.due_date], ["Status", (o) => badge(o.status)]], orders, "No job work yet.")}</div>
    <div class="card"><h3>Our material at vendors</h3>
      ${table([["Vendor", (m) => m.vendor_name], ["Order", (m) => m.sc_no], ["Item", itemCell], ["Quantity", (m) => html`${qty(m.qty_at_vendor)} ${m.uom}`, "num"], ["Value", (m) => money(m.value_at_vendor), "num"],
        ["Oldest sent", (m) => `${m.oldest_date} (${m.days_out} days)`], ["Return by", (m) => html`${m.return_by} ${m.overdue && badge("overdue")}`]], held, "Vendors hold nothing of ours.")}
      <p class="muted small mt-12">Under GST, inputs not back within one year of sending count as a supply to the job worker.</p></div>`);
  const terms = [
    { name: "rate", label: "Rate ₹ per unit", type: "number" }, { name: "tax_rate", label: "GST %", type: "number", value: 18 },
    { name: "tds_rate", label: "TDS %", type: "number", value: 0 }, { name: "due_date", label: "Due", type: "date", value: new Date().toLocaleDateString("en-CA") }];
  const vendor = { name: "vendor_id", label: "Vendor", type: "select", required: true, options: vendors.map((v) => [v.id, v.name]) };
  const create = async (d) => view.go(jobWorkScreen, (await view.post("/subcontract/orders", d)).id);
  view.actions = {
    view: ({ id }) => view.go(jobWorkScreen, id),
    create: () => openForm({ title: "New job work order", note: "The item's BOM lists what we send to the vendor.", submit: "Create", onSubmit: create,
      fields: [vendor, { name: "item_id", label: "Item they make", type: "select", required: true, options: [...makeable] }, { name: "qty", label: "Quantity", type: "number", required: true }, { ...terms[0], required: true }, ...terms.slice(1)] }),
    operation: () => openForm({ title: "Send out an operation", note: "Leave the rate blank to use the one on the routing.", submit: "Create", onSubmit: create,
      fields: [vendor, { name: "job_card_id", label: "Operation", type: "select", required: true, options: operations.map((o) => [o.id, `${o.wo_no} · ${o.name} · ${o.item_name}`]) }, ...terms] }),
  };
}

async function jobWorkScreen(view, id) {
  const o = await view.get(`/subcontract/orders/${id}`);
  const whole = o.order_type === "item";
  const unsent = o.materials.filter((m) => m.qty_required > m.qty_sent);
  const atVendor = o.materials.filter((m) => m.at_vendor > 0);
  const unbilled = o.charges_accrued - o.charges_billed;
  const ended = ["closed", "cancelled"].includes(o.status);
  view.show(html`
    <div class="card"><div class="row between mb-12"><div><h3>${o.sc_no} · ${o.vendor_name}</h3>
      <div class="muted small">${o.item_name}: ${qty(o.qty_received)} of ${qty(o.qty)} ${o.uom} received${o.qty_rejected ? html`, ${qty(o.qty_rejected)} rejected` : ""} · ${money(o.rate)} each · due ${o.due_date}</div></div>${badge(o.status)}</div>
      <div class="mfg-actions">${button("← All job work", "back")}
        ${whole && o.status === "open" && unsent.length > 0 && button("Send material", "send", {}, "primary")}
        ${o.status === "open" && button("Receive", "receive", {}, "ok")}
        ${atVendor.length > 0 && !ended && html`${button("Take material back", "takeBack")} ${button("Write off a loss", "loss")}`}
        ${unbilled > 0 && button(`Bill ${money(unbilled)}`, "bill", {}, "primary")}
        ${!ended && button("Close", "close")}</div></div>
    ${whole && html`<div class="card"><h3>Material</h3>${table([["Item", itemCell], ["Needed", (m) => html`${qty(m.qty_required)} ${m.uom}`, "num"], ["Sent", (m) => qty(m.qty_sent), "num"], ["Used", (m) => qty(m.qty_consumed), "num"],
      ["Returned", (m) => qty(m.qty_returned), "num"], ["Lost", (m) => qty(m.qty_lost), "num"], ["At vendor", (m) => html`<b>${qty(m.at_vendor)}</b>`, "num"]], o.materials)}</div>`}
    <div class="card"><h3>Challans</h3>${table([["Challan", (c) => c.challan_no], ["Type", (c) => DIRECTIONS[c.direction]], ["Date", (c) => c.challan_date],
      ["Contents", (c) => c.lines.map((l) => `${qty(l.qty)} ${l.uom} ${l.item_name}${l.batch_no ? ` (${l.batch_no})` : ""}`).join(", ")], ["Vehicle", (c) => c.vehicle_no], ["E-way bill", (c) => c.eway_bill_no]], o.challans, "None yet.")}</div>`);
  const act = (path) => (d) => view.post(`/subcontract/orders/${id}/${path}`, d).then(view.reload);
  const pick = (rows) => ({ name: "material_id", label: "Item", type: "select", required: true, options: rows.map((m) => [m.id, `${m.sku} · ${m.item_name}`]) });
  const amount = { name: "qty", label: "Quantity", type: "number", required: true };
  const tracking = [{ name: "batch_no", label: "Batch" }, { name: "serial_nos", label: "Serials, comma-separated" }];
  const transport = [{ name: "challan_date", label: "Date", type: "date", value: new Date().toLocaleDateString("en-CA") }, { name: "vehicle_no", label: "Vehicle number" }, { name: "eway_bill_no", label: "E-way bill number" }];
  view.actions = {
    back: () => view.go(jobWorkTab),
    send: () => openForm({ title: "Send material", submit: "Send on challan",
      fields: [...transport, { name: "lines", label: "Material", initial: unsent.map((m) => ({ material_id: m.id, qty: +(m.qty_required - m.qty_sent).toFixed(4) })), rows: [pick(o.materials), amount, ...tracking] }],
      onSubmit: (d) => {
        if (!d.lines.length) throw new Error("Add at least one line");
        return act("send")({ ...d, lines: d.lines.map(splitSerials) });
      } }),
    receive: () => openForm({ title: "Receive from vendor", submit: "Receive", note: whole ? "Material is used up in proportion to the BOM. Good and rejected units both use it." : "This books the units on the work order's operation.",
      fields: [{ name: "qty_good", label: "Good units", type: "number", value: +(o.qty - o.qty_received - o.qty_rejected).toFixed(4) }, { name: "qty_rejected", label: "Rejected units", type: "number" }, { name: "reject_reason", label: "Reason for rejects" },
        { name: "vendor_challan_no", label: "Vendor's challan number" }, ...(whole ? tracking : [])],
      onSubmit: (d) => act("receive")(splitSerials(d)) }),
    takeBack: () => openForm({ title: "Take material back", submit: "Return to stock", fields: [pick(atVendor), amount, ...tracking, ...transport], onSubmit: (d) => act("return")(splitSerials(d)) }),
    loss: () => openForm({ title: "Write off a loss at the vendor", submit: "Write off", note: "The cost goes to Manufacturing Variance.", fields: [pick(atVendor), amount, { name: "reason", label: "Reason", required: true }, ...tracking], onSubmit: (d) => act("write-off")(splitSerials(d)) }),
    bill: () => openForm({ title: `Bill ${money(unbilled)} plus GST`, submit: "Create vendor bill", fields: [{ name: "vendor_invoice_no", label: "Vendor's invoice number" }], onSubmit: act("bill") }),
    close: () => act("close")({}),
  };
}
