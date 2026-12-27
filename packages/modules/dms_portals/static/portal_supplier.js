import { badge, button, card, confirmAction, date, dueNote, empty, facts, figures, html, money, openForm, qty, sentence, table, today } from "/js/ui.js";
import { readFile } from "./files.js";
import { documentsTab, printed, welcome } from "./portal_shared.js";

const MAX_INVOICE = 8 * 1024 * 1024;
const REQUEST = { invited: ["pending", "Waiting for you"], replied: ["accepted", "Price sent"], declined: ["draft", "You declined"], won: ["won", "You were chosen"], closed: ["closed", "Closed"] };
const INVOICE = { submitted: ["pending", "Being checked"], accepted: ["accepted", "Accepted"], rejected: ["rejected", "Refused"] };
const BILL = { debit_note: "Debit note", opening_balance: "Balance brought in" };
const answerOf = (o) => (!o.reply ? (o.open ? badge("pending", "Waiting for you") : "–") : o.reply.response === "accepted" ? badge("accepted", "You accepted") : badge("open", "You asked a question"));

async function homeTab(view) {
  const me = await view.get("/home");
  const todo = [[me.to_answer, "order", "to confirm", "orders", "See orders"], [me.price_requests, "price request", "to answer", "prices", "Give a price"]].filter(([n]) => n > 0);
  view.show(html`${welcome(me)}${figures([[me.owed < 0 ? "Paid to you in advance" : "We owe you", money(Math.abs(me.owed))], ["Orders to deliver", me.to_deliver], ["Orders to confirm", me.to_answer], ["Price requests to answer", me.price_requests]])}
    ${card("To do", todo.length ? html`<ul class="plain">${todo.map(([n, what, act, tab, label]) => html`<li class="row between">${n} ${what}${n > 1 && "s"} ${act} ${button(label, "tab", { tab }, "primary")}</li>`)}</ul>` : html`<p class="muted">Nothing is waiting for you.</p>`)}`);
  view.actions = { tab: ({ tab }) => view.jump(tab, tab === "orders" ? ordersTab : pricesTab) };
}

async function pricesTab(view) {
  const { requests } = await view.get("/price-requests");
  view.show(requests.length ? html`${requests.map((r) => html`<section class="card"><div class="card-head"><div><h3>${r.title}</h3><p>${r.rfq_no}, ${date(r.created_at)}</p></div><div class="actions">${badge(...REQUEST[r.state])}
      ${r.can_reply && html`${r.state !== "declined" && button("Can't supply", "decline", { id: r.id })}${button(r.reply ? "Change price" : "Give a price", "price", { id: r.id }, "primary")}`}</div></div>
      ${table([["Item", (i) => html`${i.name}<span class="sub">${i.code}</span>`], ["Quantity", (i) => `${qty(i.qty)} ${i.uom}`, "num"], ["Note", (i) => i.note || "–"]], r.items)}
      ${facts([["Answer by", r.can_reply && r.reply_by && html`${date(r.reply_by)} <span class="muted">${dueNote(r.reply_by)}</span>`], ["Your price", r.reply && money(r.reply.unit_price_total)], ["Freight", r.reply && money(r.reply.freight_cost)], ["Delivery", r.reply && `${r.reply.lead_time_days} days`], ["Your note", r.reply?.notes]])}</section>`)}`
    : html`<section class="card">${empty("No price requests at the moment.")}</section>`);
  const find = (id) => requests.find((r) => r.id === id);
  view.actions = {
    price: ({ id }) => openForm({
      title: find(id).title, note: "Give one price for everything asked, without GST.", submit: "Send price", values: find(id).reply || {},
      fields: [{ name: "unit_price_total", label: "Price for all, ₹", type: "number", required: true }, { name: "freight_cost", label: "Freight, ₹", type: "number" }, { name: "lead_time_days", label: "Days to deliver", type: "number", required: true }, { name: "notes", label: "Note", type: "textarea", wide: true, placeholder: "Payment terms, validity, make" }],
      live: (d) => d.unit_price_total && html`Total <b>${money(Number(d.unit_price_total) + Number(d.freight_cost || 0))}</b>`,
      onSubmit: (d) => view.post(`/price-requests/${id}/reply`, d).then(view.reload),
    }),
    decline: ({ id }) => confirmAction("Tell us you can't supply this?", find(id).reply ? "The price you gave is taken back." : "", "Can't supply", () => view.post(`/price-requests/${id}/reply`, { declined: true }).then(view.reload)),
  };
}

async function ordersTab(view, { id } = {}) {
  const { orders } = await view.get("/purchase-orders");
  const o = orders.find((x) => x.id === id);
  if (o) {
    const send = o.lines.some((l) => l.to_send > 0);
    view.show(html`<section class="card"><div class="card-head"><div><h3>Order ${o.po_no}</h3><p>${date(o.order_date)}</p></div><div class="actions">${button("All orders", "back")}${printed("purchase_order", o.id, "Print", "btn sm")}
          ${o.status !== "billed" && button("Ask a question", "question")}${o.reply?.response === "accepted" ? send && button("Send goods", "ship", {}, "primary") : o.open && button("Accept order", "accept", {}, "primary")}</div></div>
        ${facts([["Total with GST", html`<b>${money(o.grand_total)}</b>`], ["Wanted by", date(o.expected_date)], ["Your answer", answerOf(o)], ["You promised", date(o.reply?.promised_date)], ["Your note", o.reply?.note]])}
        ${table([["Item", (l) => l.description], ["Ordered", (l) => qty(l.qty), "num"], ["Received", (l) => qty(l.received_qty), "num"], ["On the way", (l) => qty(l.on_the_way), "num"], ["Price", (l) => money(l.unit_cost), "num"], ["Amount", (l) => money(l.line_total), "num"]], o.lines)}</section>
      ${card("Shipments", table([["Notice", (s) => s.asn_no], ["Goods", (s) => s.lines.map((l) => html`<div>${qty(l.qty)} × ${l.description}</div>`)], ["Sent", (s) => date(s.ship_date)], ["Arrives", (s) => date(s.arrival_date)], ["Transport", (s) => html`${s.carrier || "–"}<span class="sub">${s.tracking_no}</span>`], ["State", (s) => (s.status === "arrived" ? badge("received", "Arrived") : badge("in_progress", "On the way"))]], o.shipments, "Nothing sent yet."), { actions: button("Send invoice", "invoice") })}`);
    const reply = (d) => view.post(`/purchase-orders/${o.id}/reply`, d).then(view.reload);
    view.actions = {
      back: () => view.go(ordersTab),
      accept: () => openForm({ title: `Accept order ${o.po_no}?`, submit: "Accept order", values: { promised_date: o.expected_date }, fields: [{ name: "promised_date", label: "You will deliver by", type: "date" }, { name: "note", label: "Note", type: "textarea", wide: true }], onSubmit: (d) => reply({ response: "accepted", ...d }) }),
      question: () => openForm({ title: "Ask about this order", submit: "Send", fields: [{ name: "note", label: "Your question", type: "textarea", wide: true, required: true }], onSubmit: (d) => reply({ response: "question", ...d }) }),
      ship: () => {
        const lines = o.lines.filter((l) => l.to_send > 0);
        openForm({
          title: "Send goods", note: "Tell us what is on the way, so we are ready to receive it.", submit: "Send notice", values: { ship_date: today(), ...Object.fromEntries(lines.map((l, i) => [`q${i}`, l.to_send])) },
          fields: [...lines.map((l, i) => ({ name: `q${i}`, label: l.description, type: "number", help: `${qty(l.to_send)} still to send` })), { heading: "Transport" }, { name: "ship_date", label: "Sent on", type: "date", required: true }, { name: "arrival_date", label: "Arrives on", type: "date", required: true }, { name: "carrier", label: "Transporter" }, { name: "tracking_no", label: "Vehicle or LR no." }],
          onSubmit: (d) => view.post(`/purchase-orders/${o.id}/shipments`, { ship_date: d.ship_date, arrival_date: d.arrival_date, carrier: d.carrier, tracking_no: d.tracking_no, lines: lines.map((l, i) => ({ line_id: l.id, qty: d[`q${i}`] || 0 })) }).then(view.reload),
        });
      },
      invoice: () => invoiceForm(view, orders, o.id),
    };
    return;
  }
  view.show(card("Purchase orders", table([
    ["Order", (x) => button(x.po_no, "open", { id: x.id })], ["Date", (x) => date(x.order_date)], ["Items", (x) => html`${x.lines[0]?.description}${x.lines.length > 1 && html`<span class="sub">and ${x.lines.length - 1} more</span>`}`], ["Wanted by", (x) => date(x.expected_date) || "–"],
    ["Amount", (x) => money(x.grand_total), "num"], ["Goods", (x) => (x.open ? badge(x.lines.some((l) => l.received_qty > 0) ? "partial" : "open", x.lines.some((l) => l.received_qty > 0) ? "Partly received" : "To deliver") : badge("received"))], ["Your answer", answerOf],
  ], orders, { empty: empty("No orders yet.", "", "truck"), search: "Find an order" })));
  view.actions = { open: (a) => view.go(ordersTab, a) };
}

const invoiceForm = (view, orders, po_id = "") => openForm({
  title: "Send an invoice", submit: "Send invoice", values: { po_id, invoice_date: today() },
  fields: [{ name: "po_id", label: "For the order", type: "select", required: true, options: orders.map((o) => [o.id, `${o.po_no}, ${money(o.grand_total)}`]) }, { name: "invoice_no", label: "Invoice number", required: true }, { name: "invoice_date", label: "Invoice date", type: "date", required: true },
    { name: "amount", label: "Amount with GST, ₹", type: "number", required: true }, { name: "file", label: "Copy of the invoice", type: "file", accept: ".pdf,.jpg,.jpeg,.png", wide: true, help: "PDF or photo, up to 8 MB" }],
  onSubmit: async ({ file, ...d }) => {
    await view.post("/supplier-invoices", { ...d, ...(file ? await readFile(file, MAX_INVOICE) : {}) });
    view.toast("Invoice sent");
    await view.jump("invoices", invoicesTab);
  },
});

async function invoicesTab(view) {
  const [{ invoices }, { orders }] = await Promise.all([view.get("/supplier-invoices"), view.get("/purchase-orders")]);
  const add = orders.length > 0 && button("Send invoice", "add", {}, "primary");
  view.show(card("Invoices you sent here", table([
    ["Invoice", (i) => i.invoice_no], ["Date", (i) => date(i.invoice_date)], ["Order", (i) => i.po_no], ["Amount", (i) => money(i.amount), "num"], ["State", (i) => html`${badge(...INVOICE[i.status])}${i.reason && html`<span class="sub">${i.reason}</span>`}`],
  ], invoices, { empty: empty("Send your invoice here and see when it is accepted and paid.", add, "wallet") }), { actions: invoices.length > 0 && add }));
  view.actions = { add: () => invoiceForm(view, orders) };
}

async function paymentsTab(view) {
  const { bills, payments } = await view.get("/payments");
  view.show(html`${card("Bills in our books", table([
      ["Your invoice", (b) => html`${b.vendor_invoice_no || b.bill_no}<span class="sub">${BILL[b.kind] || ""} ${b.bill_no}</span>`], ["Date", (b) => date(b.bill_date)], ["Amount", (b) => money(b.grand_total), "num"], ["TDS held back", (b) => (b.tds_amount > 0 ? money(b.tds_amount) : "–"), "num"],
      ["Paid", (b) => money(b.paid_amount), "num"], ["Still to pay", (b) => (b.kind === "debit_note" ? "–" : b.balance_due > 0 ? html`${money(b.balance_due)}<span class="sub">Due ${date(b.due_date)}</span>` : badge("paid")), "num"],
    ], bills, { empty: "No bills yet.", export: "Bills" }))}
    ${card("Payments made to you", table([["Date", (p) => date(p.payment_date)], ["Payment", (p) => p.payment_no], ["For", (p) => p.for || "On account"], ["How", (p) => html`${sentence(p.payment_mode)}<span class="sub">${p.reference}</span>`], ["Amount", (p) => money(p.amount), "num"]], payments, { empty: "No payments yet.", export: "Payments" }))}`);
}

export const SUPPLIER_TABS = [["home", "Home", homeTab], ["prices", "Price requests", pricesTab], ["orders", "Orders", ordersTab], ["invoices", "Invoices", invoicesTab], ["payments", "Payments", paymentsTab], ["documents", "Documents", documentsTab]];
