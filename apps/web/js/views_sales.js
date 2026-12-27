import { can, state } from "./api.js";
import { GSTIN, STATES, stateName } from "./india.js";
import { fillPrice, itemLines, lineTotals, nextCode, toLines } from "./order_lines.js";
import { badge, button, card, date, facts, figures, html, money, openForm, openSheet, qty, rupees, screens, sentence, table } from "./ui.js";

const write = () => can("sales.write");
const left = (l) => Math.max(0, Number(l.qty) - Number(l.delivered_qty));
const canDeliver = (o) => o.status !== "cancelled" && o.lines.some((l) => left(l) > 0);
const STATUS = { confirmed: ["pending", "To deliver"], invoiced: ["invoiced", "Delivered and billed"] };
const soBadge = (o) => badge(...(STATUS[o.status] || [o.status]));

// ── Orders and quotes ───────────────────────────────────────────────────
async function ordersTab(view) {
  const [{ orders }, { customers }] = await Promise.all([view.get("/sales/orders"), view.get("/sales/customers")]);
  const waiting = orders.filter(canDeliver);
  view.show(html`
    ${figures([["To deliver", waiting.length], ["Worth", rupees(waiting.reduce((s, o) => s + Number(o.grand_total), 0))], ["All orders", orders.length], ["Customers", customers.length]])}
    ${card("Sales orders", table([
      ["Order", (o) => button(o.order_no, "open", { id: o.id })], ["Customer", (o) => o.customer_name], ["Date", (o) => date(o.order_date)],
      ["Items", (o) => html`${o.lines[0]?.description}${o.lines.length > 1 && html`<span class="sub">and ${o.lines.length - 1} more</span>`}`], ["Total", (o) => money(o.grand_total), "num"], ["Status", soBadge],
      ["", (o) => write() && canDeliver(o) && button("Deliver", "deliver", { id: o.id }), "do"],
    ], orders, { search: "Find an order or customer", export: "Sales orders", empty: "No sales orders yet." }), { actions: write() && html`${button("Make a quote", "quote")}${button("New sales order", "create", {}, "primary")}` })}`);
  view.actions = {
    open: ({ id }) => view.go(orderScreen, id), create: () => orderForm(view, customers), quote: () => quoteForm(view, customers),
    deliver: ({ id }) => deliverForm(view, orders.find((o) => o.id === id)),
  };
}

async function itemsForSale(view, customers) {
  if (!customers.length) throw new Error("Add a customer first, on the Customers tab.");
  const { items } = await view.api("/api/v1/inventory/items");
  if (!items.length) throw new Error("Add an item in Stock first.");
  return items;
}
const customerField = (customers) => ({ name: "customer_id", label: "Customer", type: "select", required: true, value: customers.length === 1 ? customers[0].id : "", options: customers.map((c) => [c.id, c.name]) });
const totalNote = (d) => { const t = lineTotals(d.lines, "unit_price"); return html`<b>${money(t.total)}</b> <span class="muted">with ${money(t.tax)} GST</span>`; };

async function orderForm(view, customers) {
  const [items, { warehouses }] = [await itemsForSale(view, customers), await view.api("/api/v1/inventory/warehouses")];
  openForm({
    title: "New sales order", submit: "Confirm order",
    fields: [customerField(customers), { name: "warehouse_id", label: "Deliver from", type: "select", required: true, value: warehouses.find((w) => w.warehouse_type === "standard")?.id, options: warehouses.filter((w) => w.warehouse_type === "standard").map((w) => [w.id, w.name]) },
      itemLines(items, "unit_price", "Price ₹ each"), { name: "reserve_stock", label: "Set this stock aside for the order", type: "checkbox", value: true }],
    onChange: (name, line) => name === "item_id" && fillPrice(line, items, "unit_price", "selling_price"),
    live: (d) => {
      const short = d.reserve_stock ? d.lines.map((l) => [items.find((i) => i.id === l.item_id), Number(l.qty || 0)]).filter(([i, n]) => i && n > i.available) : [];
      return html`${totalNote(d)}${short.map(([i]) => html`<span class="sub late">Only ${qty(i.available)} ${i.uom} of ${i.name} free. Untick "Set this stock aside" to take the order anyway.</span>`)}`;
    },
    onSubmit: async (d) => {
      const order = await view.post("/sales/orders", { ...d, lines: toLines(d.lines, items, "unit_price") });
      view.toast(`${order.order_no} confirmed`);
      view.go(orderScreen, order.id);
    },
  });
}

async function quoteForm(view, customers) {
  const items = await itemsForSale(view, customers);
  openForm({
    title: "Make a quote", submit: "Make quote", note: "You can print it or save it as a PDF to send.",
    fields: [customerField(customers), { name: "discount_pct", label: "Discount %", type: "number", value: 0, help: "15% or more is sent for approval" }, itemLines(items, "unit_price", "Price ₹ each")],
    onChange: (name, line) => name === "item_id" && fillPrice(line, items, "unit_price", "selling_price"),
    live: (d) => { const cut = 1 - Number(d.discount_pct || 0) / 100; const t = lineTotals(d.lines, "unit_price"); return html`<b>${money(t.total * cut)}</b> <span class="muted">with GST</span>`; },
    onSubmit: async (d) => {
      const quote = await view.post("/sales/quotations", { ...d, lines: toLines(d.lines, items, "unit_price") });
      setTimeout(() => orderSheet("Quotation", quote.quote_no, quote.created_at, quote.customer_name, quote.lines, quote, Number(quote.discount_pct)));
    },
  });
}

function orderSheet(title, number, when, customer, lines, sums, discount = 0) {
  const { company } = state.bootstrap;
  openSheet(html`<header><div><h2>${company.legal_name || company.name}</h2><div>GSTIN ${company.tax_id}</div></div><div class="num"><h2>${title}</h2><div>${number}</div><div>${date(when)}</div></div></header>
    <div class="parties"><div>For<br><b>${customer}</b></div></div>
    <div class="table-wrap"><table><thead><tr><th>Item</th><th class="num">Qty</th><th class="num">Rate</th><th class="num">GST</th><th class="num">Amount</th></tr></thead><tbody>${lines.map((l) => html`<tr><td>${l.description}</td><td class="num">${qty(l.qty)}</td><td class="num">${money(l.unit_price)}</td><td class="num">${qty(l.tax_rate)}%</td><td class="num">${money(l.line_total)}</td></tr>`)}</tbody></table></div>
    <table class="sums"><tbody><tr><td>Before GST${discount > 0 && `, after ${qty(discount)}% off`}</td><td class="num">${money(sums.subtotal)}</td></tr><tr><td>GST</td><td class="num">${money(sums.tax_total)}</td></tr><tr class="total"><td>Total</td><td class="num">${money(sums.grand_total)}</td></tr></tbody></table>`);
}

async function deliverForm(view, order) {
  const { warehouses } = await view.api("/api/v1/inventory/warehouses");
  openForm({
    title: `Deliver ${order.order_no}`, submit: "Deliver and create invoice", note: `Takes ${order.lines.filter((l) => left(l) > 0).map((l) => `${qty(left(l))} ${l.description}`).join(", ")} out of stock and bills ${order.customer_name}.`,
    fields: [{ name: "warehouse_id", label: "Send from", type: "select", required: true, value: warehouses.find((w) => w.warehouse_type === "standard")?.id, options: warehouses.filter((w) => w.warehouse_type === "standard").map((w) => [w.id, w.name]) },
      { name: "carrier", label: "Transporter" }, { name: "tracking_no", label: "LR or tracking number" }],
    onSubmit: async (d) => {
      const res = await view.post(`/sales/orders/${order.id}/deliver`, d);
      view.toast(`Delivered. Invoice ${res.invoice.invoice_no} is ready.`);
      view.go(orderScreen, order.id);
    },
  });
}

async function orderScreen(view, id) {
  const [{ orders }, ar] = await Promise.all([view.get("/sales/orders"), can("finance.read") ? view.maybe("/finance/ar/invoices") : null]);
  const o = orders.find((x) => x.id === id);
  const bills = (ar?.invoices || []).filter((i) => i.ref_id === id);
  view.show(html`<section class="card"><div class="card-head"><div><h3>${o.order_no} · ${o.customer_name}</h3></div><div class="actions">${button("All orders", "back")}${button("Print", "print")}${write() && canDeliver(o) && button("Deliver", "deliver", {}, "primary")}</div></div>
    ${facts([["Status", soBadge(o)], ["Ordered", date(o.order_date)], ["Before GST", money(o.subtotal)], ["GST", money(o.tax_total)], ["Total", money(o.grand_total)],
      ["Invoice", bills.length > 0 && bills.map((b) => html`<a href="#/finance/invoices?q=${b.invoice_no}">${b.invoice_no}</a> `)]])}
    ${table([["Item", (l) => l.description], ["Ordered", (l) => qty(l.qty), "num"], ["Delivered", (l) => qty(l.delivered_qty), "num"], ["Price each", (l) => money(l.unit_price), "num"], ["GST", (l) => `${qty(l.tax_rate)}%`, "num"], ["Total", (l) => money(l.line_total), "num"]], o.lines)}</section>`);
  view.actions = {
    back: () => view.go(ordersTab), deliver: () => deliverForm(view, o),
    print: () => orderSheet("Sales order", o.order_no, o.order_date, o.customer_name, o.lines, o),
  };
}

// ── Customers ───────────────────────────────────────────────────────────
async function customersTab(view) {
  const { customers } = await view.get("/sales/customers");
  view.show(card("Customers", table([
    ["Customer", (c) => button(c.name, "open", { id: c.id })], ["Contact", (c) => html`${c.phone && html`<a href="tel:${c.phone}">${c.phone}</a>`}${c.email && html`<span class="sub">${c.email}</span>`}`],
    ["GSTIN", (c) => html`${c.gstin || "–"}<span class="sub">${stateName(c.state_code)}</span>`], ["Owes you", (c) => html`<b>${money(c.outstanding)}</b>${c.credit_hold && html`<span class="sub late">Over the limit or late</span>`}`, "num"],
    ["Credit limit", (c) => (Number(c.credit_limit) ? rupees(c.credit_limit) : "None"), "num"],
  ], customers, { search: "Find a name, phone or GSTIN", export: "Customers", empty: "No customers yet." }), { actions: write() && button("New customer", "create", {}, "primary") }));
  view.actions = {
    open: ({ id }) => view.go(customerScreen, id),
    create: () => openForm({
      title: "New customer", submit: "Add customer",
      fields: [{ name: "name", label: "Business name", required: true, wide: true }, { name: "code", label: "Code", required: true, value: nextCode("CUST", customers) }, { name: "phone", label: "Phone", type: "tel", help: "Used for WhatsApp reminders" }, { name: "email", label: "Email", type: "email" },
        { name: "gstin", label: "GSTIN", ...GSTIN }, { name: "state_code", label: "State", type: "select", required: true, value: state.bootstrap.company.state_code, options: STATES, help: "Decides CGST and SGST, or IGST" },
        { name: "credit_limit", label: "Credit limit ₹", type: "number", help: "Leave empty for no limit" }, { name: "price_tier", label: "Price list", type: "select", required: true, value: "standard", options: ["standard", "wholesale", "retail", "distributor"].map((t) => [t, sentence(t)]) }],
      onChange: (name, form) => { // the first two digits of a GSTIN are the state
        const field = form.querySelector('[name="gstin"]');
        const code = field.value.trim().slice(0, 2);
        if (name === "gstin" && STATES.some(([s]) => s === code)) form.querySelector('[name="state_code"]').value = code;
      },
      onSubmit: async (d) => {
        if (customers.some((c) => c.code === d.code.toUpperCase())) throw new Error("That code is already used.");
        await view.post("/sales/customers", { ...d, gstin: (d.gstin || "").toUpperCase() });
        view.toast(`${d.name} added`);
        view.reload();
      },
    }),
  };
}

async function customerScreen(view, id) {
  const [{ customers }, { orders }, ar] = await Promise.all([view.get("/sales/customers"), view.get("/sales/orders"), can("finance.read") ? view.maybe("/finance/ar/invoices") : null]);
  const c = customers.find((x) => x.id === id);
  view.show(html`<section class="card"><div class="card-head"><div><h3>${c.name}</h3><p>${c.code}</p></div><div class="actions">${button("All customers", "back")}</div></div>
      ${facts([["Owes you", money(c.outstanding)], ["Credit limit", Number(c.credit_limit) ? money(c.credit_limit) : "None"], ["Phone", c.phone && html`<a href="tel:${c.phone}">${c.phone}</a>`], ["Email", c.email], ["GSTIN", c.gstin], ["State", stateName(c.state_code)], ["Price list", sentence(c.price_tier)]])}</section>
    <div class="grid-2">${ar && card("Invoices", table([["Invoice", (i) => html`<a href="#/finance/invoices?q=${i.invoice_no}">${i.invoice_no}</a>`], ["Date", (i) => date(i.issue_date)], ["Total", (i) => money(i.grand_total), "num"], ["Still due", (i) => (i.invoice_type === "credit_note" ? "Credit" : money(i.balance_due)), "num"]], ar.invoices.filter((i) => i.customer_id === id), "No invoices yet."))}
      ${card("Orders", table([["Order", (o) => button(o.order_no, "order", { id: o.id })], ["Date", (o) => date(o.order_date)], ["Total", (o) => money(o.grand_total), "num"], ["Status", soBadge]], orders.filter((o) => o.customer_id === id), "No orders yet."))}</div>`);
  view.actions = { back: () => view.go(customersTab), order: ({ id: order }) => view.jump("orders", orderScreen, order) };
}

// ── Enquiries and deals ─────────────────────────────────────────────────
async function leadsTab(view) {
  const [{ leads }, { pipeline }] = await Promise.all([view.get("/crm/leads"), view.get("/crm/pipeline")]);
  const stages = Object.entries(pipeline);
  const open = stages.filter(([s]) => !["won", "lost"].includes(s)).flatMap(([, deals]) => deals);
  view.show(html`
    ${card("Deals", html`<div class="board">${stages.map(([stage, deals]) => html`<section><h4>${sentence(stage)}<span>${deals.length}</span></h4>${deals.map((d) => html`<article><b>${d.title.replace(/^Deal - /, "")}</b><span class="sub">${rupees(d.value)}, ${d.probability_pct}% likely</span></article>`)}</section>`)}</div>`,
      { note: open.length ? `${rupees(open.reduce((s, d) => s + Number(d.value), 0))} in play` : "Turn an enquiry into a deal to see it here" })}
    ${card("Enquiries", table([
      ["Name", (l) => html`<b>${l.name}</b><span class="sub">${l.company_name}</span>`], ["Contact", (l) => html`${l.phone && html`<a href="tel:${l.phone}">${l.phone}</a>`}<span class="sub">${l.email}</span>`], ["Came from", (l) => sentence(l.source)],
      ["Worth about", (l) => rupees(l.estimated_value), "num"], ["Status", (l) => badge(l.status, l.status === "converted" ? "Now a deal" : l.status)], ["", (l) => write() && l.status !== "converted" && button("Make it a deal", "convert", { id: l.id }), "do"],
    ], leads, { search: "Find an enquiry", export: "Enquiries", empty: "No enquiries yet. Note down everyone who asks for a price." }), { actions: write() && button("New enquiry", "create", {}, "primary") })}`);
  view.actions = {
    convert: ({ id }) => view.post(`/crm/leads/${id}/convert`).then(view.reload),
    create: () => openForm({
      title: "New enquiry", submit: "Save enquiry",
      fields: [{ name: "name", label: "Who asked?", required: true }, { name: "company_name", label: "Business" }, { name: "phone", label: "Phone", type: "tel" }, { name: "email", label: "Email", type: "email" }, { name: "estimated_value", label: "Worth about ₹", type: "number" },
        { name: "source", label: "Came from", type: "select", required: true, value: "referral", options: [["referral", "Someone referred them"], ["web", "Website"], ["email", "Email"], ["campaign", "Advert or fair"], ["manual", "Walked in or called"]] }],
      onSubmit: (d) => view.post("/crm/leads", d).then(view.reload),
    }),
  };
}

export const renderSales = screens({ base: "/api/v1", tabs: [["orders", "Orders", ordersTab], ["customers", "Customers", customersTab], ["enquiries", "Enquiries and deals", leadsTab]] });
