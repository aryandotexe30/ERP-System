import { can } from "./api.js";
import { GSTIN, STATES } from "./india.js";
import { badge, button, card, changed, date, dueNote, facts, figures, html, money, notesLink, openForm, printLink, qty, rupees, screens, table, today } from "./ui.js";
import { requestsTab, setOrderScreens } from "./purchase_requests.js";
import { fillPrice, inUse, itemLines, lineTotals, nextCode, storeField, stores, toLines } from "./order_lines.js";

const APPROVAL_LIMIT = 100000; // the server's default limit for a second person's approval
const write = () => can("procurement.write");
const left = (l) => Math.max(0, Number(l.qty) - Number(l.received_qty));
const canReceive = (p) => !["pending_approval", "rejected", "cancelled", "draft"].includes(p.status) && p.lines.some((l) => left(l) > 0);
const STATUS = { approved: "Ordered", pending_approval: "Waiting for approval", partial_received: "Part received", rejected: "Refused", cancelled: "Cancelled", received: "Received", billed: "Billed" };
const poBadge = (p) => badge(p.status === "approved" ? "ordered" : p.status, STATUS[p.status]);

async function ordersTab(view) {
  const [{ purchase_orders: orders }, { vendors }] = await Promise.all([view.get("/purchase-orders"), view.get("/vendors")]);
  const coming = orders.filter(canReceive);
  const late = coming.filter((p) => p.expected_date < today());
  view.show(html`
    ${figures([["On order", coming.length], ["Late", late.length, late.slice(0, 2).map((p) => p.vendor_name).join(", "), late.length > 0], ["Waiting for approval", orders.filter((p) => p.status === "pending_approval").length], ["Suppliers", vendors.length]])}
    ${card("Purchase orders", table([
      ["Order", (p) => button(p.po_no, "open", { id: p.id })], ["Supplier", (p) => p.vendor_name], ["Items", (p) => html`${p.lines[0]?.description}${p.lines.length > 1 && html`<span class="sub">and ${p.lines.length - 1} more</span>`}`],
      ["Expected", (p) => html`${date(p.expected_date)}${canReceive(p) && html`<span class="sub">${dueNote(p.expected_date)}</span>`}`], ["Total", (p) => money(p.grand_total), "num"], ["Status", poBadge],
      ["", (p) => write() && canReceive(p) && button("Receive goods", "receive", { id: p.id }), "do"],
    ], orders, { search: "Find an order or supplier", export: "Purchase orders", empty: "No purchase orders yet." }), { actions: write() && html`${button("Reorder low stock", "reorder")}${button("New purchase order", "create", {}, "primary")}` })}`);
  const find = (id) => orders.find((p) => p.id === id);
  const { rfq } = view.query;
  view.actions = {
    fromPrices: () => orderFromPrices(view, rfq),
    open: ({ id }) => view.go(orderScreen, id), receive: ({ id }) => receiveForm(view, find(id)),
    create: () => orderForm(view, vendors),
    // Start an order with everything that is low, enough to bring it back to twice the reorder level.
    reorder: async () => {
      const { items } = await view.api("/api/v1/inventory/low-stock");
      if (!items.length) { view.toast("Nothing is low. Every item is above its reorder level."); return; }
      await orderForm(view, vendors, {
        title: "Reorder low stock", note: "Quantities bring each item to twice its reorder level. Change anything you like.",
        lines: items.map((i) => ({ item_id: i.id, qty: Math.max(1, i.reorder_level * 2 - i.available), unit_cost: Number(i.standard_cost), tax_rate: Number(i.tax_rate) })),
      });
    },
  };
}

/** The order for a price request, from the supplier chosen there. They gave one price for everything, so it is shared over the items by their usual cost. */
async function orderFromPrices(view, id) {
  const [{ vendors }, { requests }, { items }] = await Promise.all([view.get("/vendors"), view.api("/api/v1/dms/portals/prices"), view.api("/api/v1/inventory/items")]);
  const r = requests.find((x) => x.id === id);
  const price = r?.prices.find((p) => p.vendor_id === r.awarded_vendor_id);
  if (!price) throw new Error("Choose a supplier in the price request first.");
  const lines = r.lines.map((l) => ({ ...l, item: items.find((i) => i.id === l.item_id) || {} }));
  const known = lines.every((l) => Number(l.item.standard_cost) > 0);
  const weight = (l) => l.qty * (known ? Number(l.item.standard_cost) : 1);
  const all = lines.reduce((sum, l) => sum + weight(l), 0);
  await orderForm(view, vendors, {
    title: `Order from ${price.vendor_name}`, vendor_id: price.vendor_id, days: price.lead_time_days, link: { rfq_id: r.id, requisition_id: r.requisition?.id },
    note: `They asked ${money(price.price)} before GST for ${r.rfq_no}.${lines.length > 1 ? " It was one price for everything, so check the split between the items." : ""}${price.freight ? ` Freight of ${money(price.freight)} is extra. Add it when the goods come.` : ""}`,
    lines: lines.map((l) => ({ item_id: l.item_id, qty: l.qty, unit_cost: (price.price * weight(l) / all / l.qty).toFixed(2), tax_rate: Number(l.item.tax_rate) })),
  });
}

/** A new order. `start` can hold the title, a note, lines, vendor_id, days until delivery, and link: the request it comes from. */
async function orderForm(view, vendors, start = {}) {
  if (!vendors.length) return supplierForm(view, vendors);
  const { items } = await view.api("/api/v1/inventory/items");
  if (!items.length) throw new Error("Add an item in Stock first.");
  const buyable = inUse(items);
  const week = new Date(Date.now() + (start.days ?? 7) * 86400000).toLocaleDateString("en-CA");
  return openForm({
    title: start.title || "New purchase order", submit: "Place order", note: start.note,
    fields: [{ name: "vendor_id", label: "Supplier", type: "select", required: true, value: start.vendor_id || (vendors.length === 1 ? vendors[0].id : ""), options: inUse(vendors).map((v) => [v.id, v.name]) }, { name: "expected_date", label: "Expected by", type: "date", required: true, value: week },
      itemLines(buyable, "unit_cost", "Cost ₹ each", start.lines)],
    onChange: (name, line) => name === "item_id" && fillPrice(line, items, "unit_cost", "standard_cost"),
    live: (d) => { const t = lineTotals(d.lines, "unit_cost"); return html`<b>${money(t.total)}</b> <span class="muted">with GST</span>${t.total >= APPROVAL_LIMIT && !can("approvals.write") && html`<span class="sub">Orders of ${rupees(APPROVAL_LIMIT)} or more go to the owner for approval</span>`}`; },
    onSubmit: async (d) => {
      const po = await view.post("/purchase-orders", { ...d, ...start.link, lines: toLines(d.lines, items, "unit_cost") });
      view.toast(`${po.po_no} ${po.status === "pending_approval" ? "sent for approval" : "placed"}`);
      view.jump("orders", orderScreen, po.id);
    },
  });
}

async function receiveForm(view, po) {
  const [{ warehouses }, { items }] = await Promise.all([view.api("/api/v1/inventory/warehouses"), view.api("/api/v1/inventory/items")]);
  const waiting = po.lines.filter((l) => left(l) > 0);
  const item = (id) => items.find((i) => i.id === id) || {};
  const tracked = waiting.some((l) => item(l.item_id).track_batch);
  openForm({
    title: `Receive goods for ${po.po_no}`, submit: "Receive into stock", note: `From ${po.vendor_name}. Remove a line that has not come yet.`,
    fields: [{ name: "warehouse_id", label: "Put them in", type: "select", required: true, value: stores(warehouses)[0]?.id, options: warehouses.map((w) => [w.id, w.name]) },
      { name: "lines", label: "What came", initial: waiting.map((l) => ({ item_id: l.item_id, qty_received: left(l) })), rows: [
        { name: "item_id", label: "Item", type: "select", required: true, lead: true, options: waiting.map((l) => [l.item_id, l.description]) }, { name: "qty_received", label: "Quantity", type: "number", required: true },
        ...(tracked ? [{ name: "batch_no", label: "Batch" }, { name: "expiry_date", label: "Expiry", type: "date" }] : [])] }],
    onSubmit: async (d) => {
      if (!d.lines.length) throw new Error("Add at least one line.");
      for (const l of d.lines) {
        if (!(Number(l.qty_received) > 0)) throw new Error("Quantities must be above zero.");
        if (item(l.item_id).track_batch && !l.batch_no) throw new Error(`Enter the batch number for ${item(l.item_id).name}.`);
      }
      const grn = await view.post("/grns", { ...d, po_id: po.id });
      view.toast(`${grn.grn_no} received into stock`);
      view.go(orderScreen, po.id);
    },
  });
}

function billForm(view, grn, name) {
  openForm({
    title: `Enter the bill for ${grn.grn_no}`, submit: "Save bill", note: `Amounts come from what ${name} delivered and the order's prices.`,
    fields: [{ name: "vendor_invoice_no", label: "Supplier's invoice number", required: true }, { name: "tds_rate", label: "TDS to deduct, %", type: "number", value: 0 }],
    onSubmit: async (d) => {
      const bill = await view.post(`/grns/${grn.id}/match-bill`, d);
      view.toast(`${bill.bill_no} saved. ${money(bill.grand_total)} to pay by ${date(bill.due_date)}.`);
      view.reload();
    },
  });
}

/** Send faulty or wrong goods back. The price and GST are those of the receipt. */
async function sendBackForm(view, grn, order) {
  const supplier = order.vendor_name;
  const came = order.lines.filter((l) => Number(l.received_qty) > 0);
  const [{ warehouses }, { items }] = await Promise.all([view.api("/api/v1/inventory/warehouses"), view.api("/api/v1/inventory/items")]);
  const item = (id) => items.find((i) => i.id === id) || {};
  const place = storeField(warehouses, "warehouse_id", "Take them from");
  openForm({
    title: `Send back goods from ${grn.grn_no}`, submit: "Send back", note: `The goods leave your stock. A debit note lowers what you owe ${supplier}.`,
    fields: [{ name: "item_id", label: "Item", type: "select", required: true, wide: true, value: came.length === 1 ? came[0].item_id : "", options: came.map((l) => [l.item_id, `${l.description}, ${qty(l.received_qty)} came`]) },
      { name: "qty", label: "Quantity", type: "number", required: true }, { ...place, value: grn.warehouse_id, options: warehouses.map((w) => [w.id, w.name]) },
      ...(came.some((l) => item(l.item_id).track_batch) ? [{ name: "batch_no", label: "Batch" }] : []),
      { name: "reason", label: "Reason", required: true, wide: true, placeholder: "Damaged, wrong size, more than ordered" }],
    onSubmit: async (d) => {
      if (!(Number(d.qty) > 0)) throw new Error("Enter a quantity above zero.");
      const back = await view.post("/returns", { ...d, qty: Number(d.qty), vendor_id: grn.vendor_id, grn_id: grn.id });
      view.toast(`${back.return_no} recorded. ${supplier} owes you a credit.`);
      view.reload();
    },
  });
}

/** Freight and other costs of bringing goods in become part of what the stock cost. */
async function extraCostForm(view, grn) {
  const { vendors } = await view.get("/vendors");
  openForm({
    title: `Add freight to ${grn.grn_no}`, submit: "Add the cost", note: "The cost is shared over the goods by value, so your stock and profit are right. A bill to pay is made for it.",
    fields: [{ name: "freight_cost", label: "Freight ₹", type: "number" }, { name: "other_charges", label: "Loading and other costs ₹", type: "number" },
      { name: "vendor_id", label: "Who is paid", type: "select", required: true, value: grn.vendor_id, options: inUse(vendors).map((v) => [v.id, v.name]), help: "Add the transporter as a supplier to choose them here" },
      { name: "lc_reference", label: "Their bill or LR number", required: true }],
    live: (d) => html`<b>${money(Number(d.freight_cost || 0) + Number(d.other_charges || 0))}</b> <span class="muted">added to the stock</span>`,
    onSubmit: async (d) => {
      if (!(Number(d.freight_cost || 0) + Number(d.other_charges || 0) > 0)) throw new Error("Enter the freight or another cost.");
      await view.post(`/grns/${grn.id}/landed-cost`, d);
      view.toast("Added to the cost of the goods. The bill is in Accounts.");
      view.reload();
    },
  });
}

/** What the buttons on a receipt do. */
const receiptActions = (view, grns, orders) => {
  const find = (id) => grns.find((g) => g.id === id);
  const order = (id) => orders.find((o) => o.id === find(id).po_id);
  return {
    bill: ({ id }) => billForm(view, find(id), order(id).vendor_name), sendBack: ({ id }) => sendBackForm(view, find(id), order(id)), extra: ({ id }) => extraCostForm(view, find(id)),
  };
};

/** Receipts with their bill, where this person may see bills. */
const receiptsTable = (grns, bills, orders) => table([
  ["Receipt", (g) => html`<b>${g.grn_no}</b>`], ["Date", (g) => date(g.receipt_date)], ["Order", (g) => { const p = orders.find((o) => o.id === g.po_id); return html`${p?.po_no}<span class="sub">${p?.vendor_name}</span>`; }],
  ["Bill", (g) => (!bills ? "–" : (bills.find((b) => b.grn_id === g.id)?.bill_no || html`<span class="late">Not entered</span>`))],
  ["", (g) => write() && bills && !bills.some((b) => b.grn_id === g.id) && button("Enter bill", "bill", { id: g.id }), "do"],
  ["", (g) => write() && html`${button("Add freight", "extra", { id: g.id })}${button("Send back", "sendBack", { id: g.id })}`, "do"],
], grns, { search: grns.length > 8 && "Find a receipt", empty: "Nothing received yet." });

const billsOrNull = async (view) => (can("finance.read") ? (await view.api("/api/v1/finance/ap/bills").catch(() => null))?.bills || null : null);

async function orderScreen(view, id) {
  const [{ purchase_orders: orders }, { grns }, bills] = await Promise.all([view.get("/purchase-orders"), view.get("/grns"), billsOrNull(view)]);
  const p = orders.find((o) => o.id === id);
  view.show(html`<section class="card"><div class="card-head"><div><h3>${p.po_no} · ${p.vendor_name}</h3></div><div class="actions">${button("All orders", "back")}${printLink("purchase_order", id)}${notesLink("purchase_order", id)}${write() && p.status !== "cancelled" && !p.lines.some((l) => Number(l.received_qty) > 0) && button("Cancel order", "cancel")}${write() && p.lines.some((l) => left(l) > 0) && !["cancelled", "rejected"].includes(p.status) && button("Split deliveries", "split")}${write() && canReceive(p) && button("Receive goods", "receive", {}, "primary")}</div></div>
      ${facts([["Status", poBadge(p)], ["Ordered", date(p.order_date)], ["Expected", date(p.expected_date)], ["Before GST", money(p.subtotal)], ["GST", money(p.tax_total)], ["Total", money(p.grand_total)]])}
      ${p.status === "pending_approval" && html`<div class="note">This order must be approved before goods can be received.${can("approvals.write") && can("core.admin") && html` <a href="#/admin/approvals">Open approvals</a>`}</div>`}
      ${table([["Item", (l) => l.description], ["Ordered", (l) => qty(l.qty), "num"], ["Received", (l) => qty(l.received_qty), "num"], ["Still to come", (l) => (left(l) ? html`<b>${qty(left(l))}</b>` : "–"), "num"], ["Cost each", (l) => money(l.unit_cost), "num"], ["Total with GST", (l) => money(l.line_total), "num"]], p.lines)}</section>
    ${p.lines.some((l) => l.deliveries.length) && card("Deliveries planned", table([["Due", (c) => date(c.due_date)], ["Item", (c) => c.item], ["Quantity", (c) => qty(c.qty), "num"], ["Still to come", (c) => (Number(c.left) ? html`<b>${qty(c.left)}</b>` : "–"), "num"]],
      p.lines.flatMap((l) => l.deliveries.map((c) => ({ ...c, item: l.description }))).sort((a, b) => a.due_date.localeCompare(b.due_date))), { note: "Planning counts each delivery on its own day" })}
    ${card("Goods received", receiptsTable(grns.filter((g) => g.po_id === id), bills, orders))}`);
  view.actions = {
    back: () => view.go(ordersTab), receive: () => receiveForm(view, p),
    split: () => openForm({
      title: `Split ${p.po_no} into deliveries`, submit: "Save deliveries", note: "What is still to come is shared equally over the deliveries. Agree the dates with the supplier.",
      fields: [{ name: "times", label: "Number of deliveries", type: "number", required: true, value: 4 }, { name: "every", label: "One every", type: "select", required: true, value: "week", options: [["day", "Day"], ["week", "Week"], ["month", "Month"]] }, { name: "first_date", label: "First delivery", type: "date", required: true, value: p.expected_date }],
      onSubmit: async (d) => { await view.post(`/purchase-orders/${id}/deliveries`, d); view.toast("Deliveries saved"); view.reload(); },
    }), ...receiptActions(view, grns, orders),
    cancel: () => openForm({
      title: `Cancel ${p.po_no}?`, note: "Tell the supplier yourself. This can't be undone.", submit: "Cancel the order", fields: [{ name: "reason", label: "Reason", wide: true, required: true }],
      onSubmit: async (d) => { await view.post(`/purchase-orders/${id}/cancel`, d); view.toast(`${p.po_no} cancelled`); view.reload(); },
    }),
  };
}

async function receiptsTab(view) {
  const [{ grns }, { purchase_orders: orders }, bills] = await Promise.all([view.get("/grns"), view.get("/purchase-orders"), billsOrNull(view)]);
  view.show(card("Goods received", receiptsTable(grns, bills, orders), { note: "Enter the supplier's bill once their invoice arrives" }));
  view.actions = receiptActions(view, grns, orders);
}

async function returnsTab(view) {
  const { returns } = await view.get("/returns");
  view.show(card("Sent back to suppliers", table([
    ["Return", (r) => html`<b>${r.return_no}</b>`], ["Date", (r) => date(r.created_at)], ["Supplier", (r) => r.vendor_name], ["Item", (r) => r.item_name], ["Quantity", (r) => `${qty(r.qty)} ${r.uom}`, "num"],
    ["Reason", (r) => r.reason || "–"], ["Debit note", (r) => r.debit_note_id && printLink("debit_note", r.debit_note_id, r.debit_note_no, "")], ["Credit with GST", (r) => money(r.grand_total), "num"],
  ], returns, { search: "Find a return or supplier", export: "Returns to suppliers", empty: "Nothing sent back. To return goods, open Goods received and choose Send back." })));
}

/** Add a supplier, or change the one given. */
function supplierForm(view, vendors, vendor) {
  const fields = [{ name: "name", label: "Business name", required: true, wide: true }, { name: "code", label: "Code", required: true, value: nextCode("VND", vendors) }, { name: "phone", label: "Phone", type: "tel" }, { name: "email", label: "Email", type: "email" },
      { name: "gstin_tax_id", label: "GSTIN", ...GSTIN }, { name: "msme_reg_no", label: "Udyam number", placeholder: "UDYAM-MH-01-0012345" }, { name: "payment_terms_days", label: "Days to pay", type: "number", value: 30 }, { name: "advance_pct", label: "Advance they want, % of the order", type: "number", value: 0 },
    { name: "state_code", label: "State", type: "select", blank: "From their GSTIN", options: STATES }, { name: "address", label: "Address", type: "textarea", wide: true, help: "Prints on purchase orders" }, ...(vendor ? [{ name: "is_active", label: "Active. Untick to stop buying from them", type: "checkbox" }] : [])];
  return openForm({
    title: vendor ? `Change ${vendor.name}` : "New supplier", submit: vendor ? "Save changes" : "Add supplier", fields, values: vendor ? { ...vendor, is_active: Number(vendor.is_active) } : {},
    onSubmit: async (d) => {
      if (vendors.some((v) => v !== vendor && v.code === d.code.toUpperCase())) throw new Error("That code is already used.");
      const data = { ...d, gstin_tax_id: (d.gstin_tax_id || "").toUpperCase() };
      if (vendor) await view.patch(`/vendors/${vendor.id}`, changed(fields, vendor, data));
      else await view.post("/vendors", data);
      view.toast(vendor ? "Changes saved" : `${d.name} added`);
      view.reload();
    },
  });
}

async function suppliersTab(view) {
  const { vendors } = await view.get("/vendors");
  view.show(card("Suppliers", table([
    ["Supplier", (v) => html`<b>${v.name}</b><span class="sub">${v.code}</span>${!Number(v.is_active) && badge("inactive", "Not active")}`], ["Contact", (v) => html`${v.phone && html`<a href="tel:${v.phone}">${v.phone}</a>`}${v.email && html`<span class="sub">${v.email}</span>`}`],
    ["GSTIN", (v) => html`${v.gstin_tax_id || "–"}${v.msme_reg_no && html`<span class="sub">${v.msme_reg_no}</span>`}`], ["Days to pay", (v) => html`${v.payment_terms_days}${Number(v.advance_pct) > 0 && html`<span class="sub">${qty(v.advance_pct)}% advance</span>`}`, "num"], ["On time", (v) => `${qty(v.on_time_rate)}%`, "num"], ["Good quality", (v) => `${qty(v.quality_score)}%`, "num"],
    ["", (v) => write() && button("Change", "edit", { id: v.id }), "do"],
  ], vendors, { search: "Find a supplier", export: "Suppliers", empty: "No suppliers yet." }), { actions: html`${can("finance.read") && html`<a class="btn sm" href="#/module/reports/statements?side=vendor">Statements</a>`}${write() && button("New supplier", "create", {}, "primary")}` }));
  view.actions = { create: () => supplierForm(view, vendors), edit: ({ id }) => supplierForm(view, vendors, vendors.find((v) => v.id === id)) };
}

setOrderScreens({ orderForm, orderScreen, poBadge });

export const renderProcurement = screens({
  base: "/api/v1/procurement",
  tabs: [["orders", "Orders", ordersTab], ["requests", "Requests", requestsTab], ["receipts", "Goods received", receiptsTab], ["returns", "Returns", returnsTab], ["suppliers", "Suppliers", suppliersTab]],
});
