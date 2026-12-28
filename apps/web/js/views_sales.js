import { can, state } from "./api.js";
import { GSTIN, STATES, stateName, whatsApp } from "./india.js";
import { belowCost, inUse, itemLines, lineTotals, nextCode, priceList, sellingPrices, stockByStore, storeField, toLines } from "./order_lines.js";
import { badge, button, card, changed, date, facts, figures, html, icon, money, notesLink, openForm, printLink, qty, rupees, screens, sentence, table, today } from "./ui.js";

const write = () => can("sales.write");
const left = (l) => Math.max(0, Number(l.qty) - Number(l.delivered_qty));
const canDeliver = (o) => !["cancelled", "project"].includes(o.status) && o.lines.some((l) => left(l) > 0);
const STATUS = { confirmed: ["pending", "To deliver"], partial_delivered: ["partial_delivered", "Part delivered"], invoiced: ["invoiced", "Delivered and billed"], project: ["running", "Being done as a project"] };
const asProject = (kind, id, taken) => write() && can("projects.write") && state.bootstrap.nav_items.some((n) => n.module_id === "projects") && html`<a class="btn sm" href="#/module/projects?${kind}=${id}">${taken ? "Open the project" : "Start a project"}</a>`;
const soBadge = (o) => badge(...(STATUS[o.status] || [o.status]));

// ── Orders ───────────────────────────────────────────────────
async function ordersTab(view) {
  const [{ orders }, { customers }] = await Promise.all([view.get("/sales/orders"), view.get("/sales/customers")]);
  const waiting = orders.filter(canDeliver);
  view.show(html`
    ${figures([["To deliver", waiting.length], ["Worth", rupees(waiting.reduce((s, o) => s + Number(o.grand_total), 0))], ["All orders", orders.length], ["Customers", customers.length]])}
    ${card("Sales orders", table([
      ["Order", (o) => button(o.order_no, "open", { id: o.id })], ["Customer", (o) => o.customer_name], ["Date", (o) => date(o.order_date)],
      ["Items", (o) => html`${o.lines[0]?.description}${o.lines.length > 1 && html`<span class="sub">and ${o.lines.length - 1} more</span>`}`], ["Total", (o) => money(o.grand_total), "num"], ["Status", soBadge],
      ["", (o) => write() && canDeliver(o) && button("Deliver", "deliver", { id: o.id }), "do"],
    ], orders, { search: "Find an order or customer", export: "Sales orders", empty: "No sales orders yet." }), { actions: write() && button("New sales order", "create", {}, "primary") })}`);
  view.actions = {
    open: ({ id }) => view.go(orderScreen, id), create: () => orderForm(view, customers),
    deliver: ({ id }) => deliverForm(view, orders.find((o) => o.id === id)),
  };
}

async function itemsForSale(view, customers) {
  if (!customers.length) throw new Error("Add a customer first, on the Customers tab.");
  const { items } = await view.api("/api/v1/inventory/items");
  const forSale = inUse(items).filter((i) => Number(i.can_be_sold));
  if (!forSale.length) throw new Error("Add an item you sell in Stock first.");
  return forSale;
}
const terms = [{ name: "deliver_by", label: "Promised delivery", type: "date", help: "The factory plans for this day. Empty means as soon as possible" }, { name: "non_cancellable", label: "Non-cancellable: the customer agreed in writing to take it", type: "checkbox" }];
const promised = (o) => [...new Set(o.lines.filter((l) => left(l) > 0 && l.promised_date).map((l) => l.promised_date))].sort();
const customerPo = [{ name: "customer_po_no", label: "Customer's PO number", help: "Printed on the invoice" }, { name: "customer_po_date", label: "Date of their PO", type: "date" }];
const customerField = (customers) => ({ name: "customer_id", label: "Customer", type: "select", required: true, value: customers.length === 1 ? customers[0].id : "", options: inUse(customers).map((c) => [c.id, c.name]) });
const totalNote = (d) => { const t = lineTotals(d.lines, "unit_price"); return html`<b>${money(t.total)}</b> <span class="muted">with ${money(t.tax)} GST</span>`; };

async function orderForm(view, customers) {
  const [items, { warehouses }] = [await itemsForSale(view, customers), await view.api("/api/v1/inventory/warehouses")];
  const prices = await priceList(view);
  const stock = await stockByStore(view, warehouses);
  openForm({
    title: "New sales order", submit: "Confirm order",
    fields: [customerField(customers), storeField(warehouses, "warehouse_id", "Deliver from"),
      itemLines(items, "unit_price", "Price ₹ each"), { name: "reserve_stock", label: "Set this stock aside for the order", type: "checkbox", value: true }, ...terms, ...customerPo],
    onChange: sellingPrices(items, customers, prices),
    live: (d) => {
      const short = d.reserve_stock ? d.lines.map((l) => [stock.get(d.warehouse_id)?.get(l.item_id), Number(l.qty || 0)]).filter(([i, n]) => i && n > i.available) : [];
      return html`${totalNote(d)}${belowCost(d.lines, items)}${short.map(([i]) => html`<span class="sub late">Only ${qty(i.available)} ${i.uom} of ${i.name} free there. Untick "Set this stock aside" to take the order anyway.</span>`)}`;
    },
    onSubmit: async (d) => {
      const order = await view.post("/sales/orders", { ...d, lines: toLines(d.lines, items, "unit_price") });
      view.toast(`${order.order_no} confirmed`);
      view.go(orderScreen, order.id);
    },
  });
}

// ── Quotes ──────────────────────────────────────────────────────────────
const inDays = (n) => new Date(Date.now() + n * 86400000).toLocaleDateString("en-CA");
function quoteBadge(q) {
  if (q.order_id) return badge("converted", "Became an order");
  if (q.status === "project") return badge("running", "Being done as a project");
  if (q.approval_status === "pending") return badge("pending", "Discount needs approval");
  if (q.approval_status === "rejected") return badge("rejected", "Discount refused");
  return q.valid_until && q.valid_until < today() ? badge("expired", "Expired") : badge("sent", "Waiting for customer");
}
const canOrder = (q) => !q.order_id && q.status !== "project" && !["pending", "rejected"].includes(q.approval_status);

async function quotesTab(view) {
  const { quotations } = await view.get("/sales/quotations");
  const open = quotations.filter((q) => !q.order_id && q.status !== "project" && q.approval_status !== "rejected");
  view.show(html`
    ${figures([["Waiting for an answer", open.length], ["Worth", rupees(open.reduce((s, q) => s + Number(q.grand_total), 0))], ["Became orders", quotations.filter((q) => q.order_id).length]])}
    ${card("Quotes", table([
      ["Quote", (q) => button(q.quote_no, "open", { id: q.id })], ["Customer", (q) => q.customer_name], ["Date", (q) => date(q.created_at)], ["Valid until", (q) => date(q.valid_until) || "–"],
      ["Items", (q) => html`${q.lines[0]?.description}${q.lines.length > 1 && html`<span class="sub">and ${q.lines.length - 1} more</span>`}`], ["Total", (q) => money(q.grand_total), "num"], ["Status", quoteBadge],
      ["", (q) => write() && canOrder(q) && button("Make it an order", "order", { id: q.id }), "do"],
    ], quotations, { search: "Find a quote or customer", export: "Quotes", empty: "No quotes yet. Send one, and turn it into an order when the customer says yes." }), { actions: write() && button("New quote", "create", {}, "primary") })}`);
  view.actions = {
    open: ({ id }) => view.go(quoteScreen, id), create: () => quoteForm(view),
    order: ({ id }) => convertForm(view, quotations.find((q) => q.id === id)),
  };
}

async function quoteForm(view) {
  const { customers } = await view.get("/sales/customers");
  const items = await itemsForSale(view, customers);
  const prices = await priceList(view);
  openForm({
    title: "New quote", submit: "Save quote", note: "You can print it, save it as a PDF or send it on WhatsApp next.",
    fields: [customerField(customers), { name: "valid_until", label: "Valid until", type: "date", value: inDays(15) }, { name: "discount_pct", label: "Discount %", type: "number", value: 0, help: "15% or more needs approval" }, itemLines(items, "unit_price", "Price ₹ each")],
    onChange: sellingPrices(items, customers, prices),
    live: (d) => { const cut = 1 - Number(d.discount_pct || 0) / 100; const t = lineTotals(d.lines, "unit_price"); return html`<b>${money(t.total * cut)}</b> <span class="muted">with GST</span>${belowCost(d.lines, items, cut)}`; },
    onSubmit: async (d) => {
      if (Number(d.discount_pct || 0) >= 100) throw new Error("The discount must be below 100%.");
      const quote = await view.post("/sales/quotations", { ...d, lines: toLines(d.lines, items, "unit_price") });
      view.toast(`${quote.quote_no} saved`);
      view.go(quoteScreen, quote.id);
    },
  });
}

async function convertForm(view, quote) {
  const { warehouses } = await view.api("/api/v1/inventory/warehouses");
  openForm({
    title: `Make ${quote.quote_no} an order`, submit: "Confirm order", note: `${quote.customer_name}, ${money(quote.grand_total)} at the quoted prices.`,
    fields: [storeField(warehouses, "warehouse_id", "Deliver from"), { name: "reserve_stock", label: "Set this stock aside for the order", type: "checkbox", value: true }, ...terms, ...customerPo],
    onSubmit: async (d) => {
      const order = await view.post(`/sales/quotations/${quote.id}/convert`, d);
      view.toast(`${order.order_no} confirmed`);
      view.jump("orders", orderScreen, order.id);
    },
  });
}

const priced = (lines) => table([["Item", (l) => l.description], ["Quantity", (l) => qty(l.qty), "num"], ["Price each", (l) => money(l.unit_price), "num"], ["GST", (l) => `${qty(l.tax_rate)}%`, "num"], ["Total", (l) => money(l.line_total), "num"]], lines);

async function quoteScreen(view, id) {
  const [q, { customers }] = await Promise.all([view.get(`/sales/quotations/${id}`), view.get("/sales/customers")]);
  const share = canOrder(q) && whatsApp(customers.find((c) => c.id === q.customer_id)?.phone, `Hello, here is our quote ${q.quote_no} from ${state.bootstrap.company.name}.\n${q.lines.map((l) => `${qty(l.qty)} x ${l.description}`).join("\n")}\nTotal with GST: ${money(q.grand_total)}${q.valid_until ? `\nValid until ${date(q.valid_until)}` : ""}`);
  view.show(html`<section class="card"><div class="card-head"><div><h3>${q.quote_no} · ${q.customer_name}</h3></div><div class="actions">${button("All quotes", "back")}${printLink("quotation", id)}${notesLink("quotation", id)}${(q.status === "project" || (canOrder(q) && q.status !== "rejected")) && asProject("quote", id, q.status === "project")}
      ${share && html`<a class="btn sm" href="${share}" target="_blank" rel="noopener">${icon("chat")}WhatsApp</a>`}${write() && canOrder(q) && button("Make it an order", "order", {}, "primary")}${q.order_id && button("Open the order", "opened", {}, "primary")}</div></div>
    ${facts([["Status", quoteBadge(q)], ["Date", date(q.created_at)], ["Valid until", date(q.valid_until)], ["Discount", Number(q.discount_pct) ? `${qty(q.discount_pct)}%` : ""], ["Before GST", money(q.subtotal)], ["GST", money(q.tax_total)], ["Total", html`<b>${money(q.grand_total)}</b>`]])}
    ${q.approval_status === "pending" && html`<div class="note">Someone else must approve this discount before the quote can become an order.${can("core.admin") && html` <a href="#/admin/approvals">Open approvals</a>`}</div>`}
    ${priced(q.lines)}</section>`);
  view.actions = { back: () => view.go(quotesTab), order: () => convertForm(view, q), opened: () => view.jump("orders", orderScreen, q.order_id) };
}

// ── Deliveries ──────────────────────────────────────────────────────────
async function deliverForm(view, order) {
  const { warehouses } = await view.api("/api/v1/inventory/warehouses");
  const stock = await stockByStore(view, warehouses);
  const waiting = order.lines.filter((l) => left(l) > 0);
  // Send from the first place that has everything
  const from = [...stock].find(([, held]) => waiting.every((l) => held.get(l.item_id)?.on_hand >= left(l)))?.[0];
  const place = storeField(warehouses, "warehouse_id", "Send from");
  openForm({
    title: `Deliver ${order.order_no}`, submit: "Deliver and create invoice", note: `What you send now leaves your stock and is billed to ${order.customer_name}. Send less to deliver the rest later.`,
    fields: [...waiting.map((l) => ({ name: l.id, label: l.description, type: "number", required: true, value: left(l), wide: waiting.length === 1, help: `${qty(left(l))} to send` })), { heading: "How it goes" }, { ...place, value: from || place.value }, { name: "carrier", label: "Transporter" }, { name: "tracking_no", label: "Vehicle or LR number" }],
    live: (d) => waiting.map((l) => [stock.get(d.warehouse_id)?.get(l.item_id), Number(d[l.id] || 0)]).filter(([i, n]) => i && n > i.on_hand)
      .map(([i]) => html`<span class="sub late">Only ${qty(i.on_hand)} ${i.uom} of ${i.name} there</span>`),
    onSubmit: async ({ warehouse_id, carrier, tracking_no, ...sent }) => {
      const quantities = Object.fromEntries(waiting.map((l) => [l.id, Number(sent[l.id])]).filter(([, n]) => n > 0));
      if (!Object.keys(quantities).length) throw new Error("Enter how many you are sending.");
      const over = waiting.find((l) => quantities[l.id] > left(l));
      if (over) throw new Error(`Only ${qty(left(over))} of ${over.description} are left to send.`);
      const res = await view.post(`/sales/orders/${order.id}/deliver`, { warehouse_id, carrier, tracking_no, quantities });
      view.toast(`Delivered. Invoice ${res.invoice.invoice_no} is ready.`);
      view.go(orderScreen, order.id);
    },
  });
}

/** Take goods back: they return to stock and the customer gets a credit note at the price they paid. */
export async function returnForm(view, { title, customer_id, lines, ...from }) {
  const { warehouses } = await view.api("/api/v1/inventory/warehouses");
  openForm({
    title, submit: "Take back and credit", note: "Goods go back into stock. A credit note is made at the price and GST they were sold at.",
    fields: [{ name: "item_id", label: "Item", type: "select", required: true, value: lines.length === 1 ? lines[0][0] : "", options: lines, wide: true }, { name: "qty", label: "Quantity", type: "number", required: true }, storeField(warehouses, "warehouse_id", "Put it back in"), { name: "reason", label: "Reason", required: true, wide: true, placeholder: "Damaged, wrong item, not needed" }],
    onSubmit: async (d) => {
      if (!(Number(d.qty) > 0)) throw new Error("Enter a quantity above zero.");
      const back = await view.api("/api/v1/sales/rmas", { method: "POST", body: JSON.stringify({ ...from, customer_id, ...d, qty: Number(d.qty) }) });
      view.toast(`${back.rma_no} recorded, and the credit note is ready`);
      view.reload();
    },
  });
}

async function returnsTab(view) {
  const [{ returns }, stock] = await Promise.all([view.get("/sales/rmas"), can("inventory.read") ? view.maybe("/inventory/items") : null]);
  const item = (r) => stock?.items.find((i) => i.id === r.item_id)?.name || "–";
  view.show(card("Returns", table([
    ["Return", (r) => html`<b>${r.rma_no}</b>`], ["Date", (r) => date(r.created_at)], ["Customer", (r) => r.customer_name], ["Item", item], ["Quantity", (r) => qty(r.qty), "num"], ["Refund each", (r) => money(r.refund_unit_price), "num"], ["Reason", (r) => r.reason],
    ["", (r) => r.credit_note_id && printLink("invoice", r.credit_note_id, "Credit note"), "do"],
  ], returns, { search: "Find a return or customer", export: "Returns", empty: "No returns. To record one, open the sales order, or the bill at the billing counter." })));
}

const deliveryTable = (deliveries, withCustomer) => table([
  ["Challan", (d) => printLink("challan", d.id, d.challan_no, "")], ["Date", (d) => date(d.dispatch_date)], ...(withCustomer ? [["Customer", (d) => d.customer_name], ["Order", (d) => button(d.order_no, "order", { id: d.order_id })]] : []),
  ["Transport", (d) => html`${d.carrier || "–"}<span class="sub">${d.tracking_no}</span>`], ["Invoice", (d) => d.invoice_id && printLink("invoice", d.invoice_id, d.invoice_no, "")],
], deliveries, { search: withCustomer && "Find a challan, customer or vehicle", export: withCustomer && "Deliveries", empty: "Nothing delivered yet." });

async function deliveriesTab(view) {
  const { deliveries } = await view.get("/sales/deliveries");
  view.show(card("Deliveries", deliveryTable(deliveries, true), { note: "Click a challan or invoice number to print it" }));
  view.actions = { order: ({ id }) => view.jump("orders", orderScreen, id) };
}

async function orderScreen(view, id) {
  const [{ orders }, { deliveries }] = await Promise.all([view.get("/sales/orders"), view.get("/sales/deliveries")]);
  const o = orders.find((x) => x.id === id);
  const sent = deliveries.filter((d) => d.order_id === id);
  const canCancel = !["cancelled", "project"].includes(o.status) && !o.lines.some((l) => Number(l.delivered_qty) > 0);
  view.show(html`<section class="card"><div class="card-head"><div><h3>${o.order_no} · ${o.customer_name}</h3></div><div class="actions">${button("All orders", "back")}${printLink("sales_order", id)}${notesLink("sales_order", id)}${(canCancel || o.status === "project") && asProject("order", id, o.status === "project")}${write() && canDeliver(o) && button("Change promise", "terms")}${write() && canCancel && !Number(o.non_cancellable) && button("Cancel order", "cancel")}${write() && sent.length > 0 && button("Record a return", "giveBack")}${write() && canDeliver(o) && button("Deliver", "deliver", {}, "primary")}</div></div>
      ${facts([["Status", soBadge(o)], ["Ordered", date(o.order_date)], ["Promised", promised(o).map(date).join(", ")], ["Can be cancelled", Number(o.non_cancellable) ? "No, agreed as non-cancellable" : ""], ["Customer's PO", o.customer_po_no && `${o.customer_po_no}${o.customer_po_date && `, ${date(o.customer_po_date)}`}`], ["Before GST", money(o.subtotal)], ["GST", money(o.tax_total)], ["Total", html`<b>${money(o.grand_total)}</b>`]])}
      ${table([["Item", (l) => l.description], ["Ordered", (l) => qty(l.qty), "num"], ["Delivered", (l) => qty(l.delivered_qty), "num"], ["Price each", (l) => money(l.unit_price), "num"], ["GST", (l) => `${qty(l.tax_rate)}%`, "num"], ["Total", (l) => money(l.line_total), "num"]], o.lines)}</section>
    ${sent.length > 0 && card("Deliveries", deliveryTable(sent))}`);
  view.actions = {
    back: () => view.go(ordersTab), giveBack: () => returnForm(view, { title: `Return from ${o.order_no}`, customer_id: o.customer_id, order_id: id, lines: o.lines.filter((l) => Number(l.delivered_qty) > 0).map((l) => [l.item_id, `${l.description}, ${qty(l.delivered_qty)} sent`]) }),
    deliver: () => deliverForm(view, o),
    terms: () => openForm({
      title: `Change the promise on ${o.order_no}`, submit: "Save", fields: terms, values: { deliver_by: promised(o)[0] || "", non_cancellable: Number(o.non_cancellable) },
      onSubmit: async (d) => { await view.post(`/sales/orders/${id}/terms`, d); view.toast("Saved"); view.reload(); },
    }),
    cancel: () => openForm({
      title: `Cancel ${o.order_no}?`, note: "Stock set aside for it is freed. This can't be undone.", submit: "Cancel the order", fields: [{ name: "reason", label: "Reason", wide: true, required: true }],
      onSubmit: async (d) => { await view.post(`/sales/orders/${id}/cancel`, d); view.toast(`${o.order_no} cancelled`); view.reload(); },
    }),
  };
}

// ── Customers ───────────────────────────────────────────────────────────
async function customersTab(view) {
  const { customers } = await view.get("/sales/customers");
  view.show(card("Customers", table([
    ["Customer", (c) => button(c.name, "open", { id: c.id })], ["Contact", (c) => html`${c.phone && html`<a href="tel:${c.phone}">${c.phone}</a>`}${c.email && html`<span class="sub">${c.email}</span>`}`],
    ["GSTIN", (c) => html`${c.gstin || "–"}<span class="sub">${stateName(c.state_code)}</span>`], ["Owes you", (c) => html`<b>${money(c.outstanding)}</b>${c.credit_hold && html`<span class="sub late">Over the limit or late</span>`}`, "num"],
    ["Credit limit", (c) => (Number(c.credit_limit) ? rupees(c.credit_limit) : "None"), "num"],
  ], customers, { search: "Find a name, phone or GSTIN", export: "Customers", empty: "No customers yet." }), { actions: html`${can("finance.read") && html`<a class="btn sm" href="#/module/reports/statements?side=customer">Statements</a>`}${write() && button("New customer", "create", {}, "primary")}` }));
  view.actions = {
    open: ({ id }) => view.go(customerScreen, id),
    create: () => customerForm(view, customers),
  };
}

/** Add a customer, or change the one given. */
function customerForm(view, customers, customer) {
  const fields = [{ name: "name", label: "Business name", required: true, wide: true }, { name: "code", label: "Code", required: true, value: nextCode("CUST", customers) }, { name: "phone", label: "Phone", type: "tel", help: "Used for WhatsApp reminders" }, { name: "email", label: "Email", type: "email" },
        { name: "gstin", label: "GSTIN", ...GSTIN }, { name: "state_code", label: "State", type: "select", required: true, value: state.bootstrap.company.state_code, options: STATES, help: "Decides CGST and SGST, or IGST" },
        { name: "credit_limit", label: "Credit limit ₹", type: "number", help: "Leave empty for no limit" }, { name: "price_tier", label: "Price list", type: "select", required: true, value: "standard", options: ["standard", "wholesale", "retail", "distributor"].map((t) => [t, sentence(t)]) },
    { name: "payment_terms_days", label: "Days to pay", type: "number", value: 30 }, { name: "billing_address", label: "Billing address", type: "textarea", wide: true, help: "Prints on quotes and invoices" }, { name: "shipping_address", label: "Delivery address, if different", type: "textarea", wide: true },
    ...(customer ? [{ name: "is_active", label: "Active. Untick to stop selling to them", type: "checkbox" }] : [])];
  openForm({
    title: customer ? `Change ${customer.name}` : "New customer", submit: customer ? "Save changes" : "Add customer", fields, values: customer ? { ...customer, is_active: Number(customer.is_active) } : {},
      onChange: (name, form) => { // the first two digits of a GSTIN are the state
        const field = form.querySelector('[name="gstin"]');
        const code = field.value.trim().slice(0, 2);
        if (name === "gstin" && STATES.some(([s]) => s === code)) form.querySelector('[name="state_code"]').value = code;
      },
      onSubmit: async (d) => {
        if (customers.some((c) => c !== customer && c.code === d.code.toUpperCase())) throw new Error("That code is already used.");
        const data = { ...d, gstin: (d.gstin || "").toUpperCase() };
        if (customer) await view.patch(`/sales/customers/${customer.id}`, changed(fields, customer, data));
        else await view.post("/sales/customers", data);
        view.toast(customer ? "Changes saved" : `${d.name} added`);
        view.reload();
      },
  });
}

async function customerScreen(view, id) {
  const [{ customers }, { orders }, ar] = await Promise.all([view.get("/sales/customers"), view.get("/sales/orders"), can("finance.read") ? view.maybe("/finance/ar/invoices") : null]);
  const c = customers.find((x) => x.id === id);
  view.show(html`<section class="card"><div class="card-head"><div><h3>${c.name}</h3><p>${c.code}</p></div><div class="actions">${button("All customers", "back")}${notesLink("customer", id)}${can("finance.read") && html`<a class="btn sm" href="#/module/reports/statements?${new URLSearchParams({ side: "customer", id })}">Statement</a>`}${write() && button("Change", "edit")}</div></div>
      ${facts([["Owes you", money(c.outstanding)], ["Credit limit", Number(c.credit_limit) ? money(c.credit_limit) : "None"], ["Phone", c.phone && html`<a href="tel:${c.phone}">${c.phone}</a>`], ["Email", c.email], ["GSTIN", c.gstin], ["State", stateName(c.state_code)], ["Days to pay", c.payment_terms_days], ["Billing address", c.billing_address], ["Status", !Number(c.is_active) && badge("inactive", "Not active")]])}</section>
    <div class="grid-2">${ar && card("Invoices", table([["Invoice", (i) => html`${printLink("invoice", i.id, i.invoice_no, "")}`], ["Date", (i) => date(i.issue_date)], ["Total", (i) => money(i.grand_total), "num"], ["Still due", (i) => (i.invoice_type === "credit_note" ? "Credit" : money(i.balance_due)), "num"]], ar.invoices.filter((i) => i.customer_id === id), "No invoices yet."))}
      ${card("Orders", table([["Order", (o) => button(o.order_no, "order", { id: o.id })], ["Date", (o) => date(o.order_date)], ["Total", (o) => money(o.grand_total), "num"], ["Status", soBadge]], orders.filter((o) => o.customer_id === id), "No orders yet."))}</div>`);
  view.actions = { back: () => view.go(customersTab), edit: () => customerForm(view, customers, c), order: ({ id: order }) => view.jump("orders", orderScreen, order) };
}

// ── Enquiries and deals ─────────────────────────────────────────────────
async function leadsTab(view) {
  const [{ leads }, { pipeline }] = await Promise.all([view.get("/crm/leads"), view.get("/crm/pipeline")]);
  const stages = Object.entries(pipeline);
  const open = stages.filter(([s]) => !["won", "lost"].includes(s)).flatMap(([, deals]) => deals);
  view.show(html`
    ${card("Deals", html`<div class="board">${stages.map(([stage, deals]) => html`<section><h4>${sentence(stage)}<span>${deals.length}</span></h4>${deals.map((d) => html`<article ${write() && html`role="button" tabindex="0" data-act="deal" data-args="${JSON.stringify({ id: d.id })}"`}><b>${d.title.replace(/^Deal - /, "")}</b><span class="sub">${rupees(d.value)}, ${d.probability_pct}% likely${d.expected_close_date && html`<br>By ${date(d.expected_close_date)}`}</span></article>`)}</section>`)}</div>`,
      { note: open.length ? `${rupees(open.reduce((s, d) => s + Number(d.value), 0))} in play` : "Turn an enquiry into a deal to see it here" })}
    ${card("Enquiries", table([
      ["Name", (l) => html`<b>${l.name}</b><span class="sub">${l.company_name}</span>`], ["Contact", (l) => html`${l.phone && html`<a href="tel:${l.phone}">${l.phone}</a>`}<span class="sub">${l.email}</span>`], ["Came from", (l) => sentence(l.source)],
      ["Worth about", (l) => rupees(l.estimated_value), "num"], ["Status", (l) => badge(l.status, l.status === "converted" ? "Now a deal" : l.status)], ["", (l) => write() && l.status !== "converted" && button("Make it a deal", "convert", { id: l.id }), "do"],
    ], leads, { search: "Find an enquiry", export: "Enquiries", empty: "No enquiries yet. Note down everyone who asks for a price." }), { actions: write() && button("New enquiry", "create", {}, "primary") })}`);
  view.actions = {
    deal: ({ id }) => {
      const deal = stages.flatMap(([, deals]) => deals).find((d) => d.id === id);
      const fields = [{ name: "stage", label: "Stage", type: "select", required: true, options: stages.map(([s]) => [s, sentence(s)]) }, { name: "value", label: "Worth ₹", type: "number" }, { name: "probability_pct", label: "Chance of winning, %", type: "number" }, { name: "expected_close_date", label: "Expected by", type: "date" }];
      openForm({ title: deal.title.replace(/^Deal - /, ""), note: "Move it along as you talk to them.", fields, values: { ...deal, value: Number(deal.value) }, onSubmit: (d) => view.patch(`/crm/opportunities/${id}`, changed(fields, deal, d)).then(view.reload) });
    },
    convert: ({ id }) => view.post(`/crm/leads/${id}/convert`).then(view.reload),
    create: () => openForm({
      title: "New enquiry", submit: "Save enquiry",
      fields: [{ name: "name", label: "Who asked?", required: true }, { name: "company_name", label: "Business" }, { name: "phone", label: "Phone", type: "tel" }, { name: "email", label: "Email", type: "email" }, { name: "estimated_value", label: "Worth about ₹", type: "number" },
        { name: "source", label: "Came from", type: "select", required: true, value: "referral", options: [["referral", "Someone referred them"], ["web", "Website"], ["email", "Email"], ["campaign", "Advert or fair"], ["manual", "Walked in or called"]] }],
      onSubmit: (d) => view.post("/crm/leads", d).then(view.reload),
    }),
  };
}

export const renderSales = screens({ base: "/api/v1", tabs: [["orders", "Orders", ordersTab], ["quotes", "Quotes", quotesTab], ["deliveries", "Deliveries", deliveriesTab], ["returns", "Returns", returnsTab], ["customers", "Customers", customersTab], ["enquiries", "Enquiries and deals", leadsTab]] });
