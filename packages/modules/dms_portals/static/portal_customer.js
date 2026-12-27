import { badge, button, card, date, dateTime, empty, facts, figures, html, money, openForm, openSheet, qty, table, today } from "/js/ui.js";
import { documentsTab, printed, welcome } from "./portal_shared.js";

const ORDER = { in_progress: ["in_progress", "Being prepared"], part_sent: ["partial", "Partly sent"], delivered: ["delivered", "Sent in full"], cancelled: ["cancelled", "Cancelled"] };
const QUOTE = { sent: ["pending", "Waiting for you"], accepted: ["accepted", "Accepted"], rejected: ["draft", "Declined"], converted: ["completed", "Ordered"], expired: ["expired", "Expired"] };
const KIND = { tax_invoice: "Invoice", credit_note: "Credit note", debit_note: "Debit note", proforma: "Proforma", opening_balance: "Balance brought in" };
const orderState = (o) => badge(...ORDER[o.state]);
const quoteState = (q) => badge(...(QUOTE[q.status] || ["draft", q.status]));

const invoiceColumns = [
  ["Invoice", (i) => html`${i.kind === "opening_balance" ? i.invoice_no : printed("invoice", i.id, i.invoice_no)}${i.kind !== "tax_invoice" && html`<span class="sub">${KIND[i.kind] || i.kind}</span>`}`], ["Date", (i) => date(i.issue_date)], ["Amount", (i) => money(i.grand_total), "num"],
  ["To pay", (i) => (i.kind === "credit_note" ? "–" : i.balance_due > 0 ? money(i.balance_due) : badge("paid")), "num"], ["Due", (i) => (i.balance_due > 0 && i.kind !== "credit_note" ? html`${date(i.due_date)}${i.overdue && html`<span class="sub late">Overdue</span>`}` : "–")],
];
const orderColumns = [
  ["Order", (o) => button(o.order_no, "order", { id: o.id })], ["Date", (o) => date(o.order_date)], ["Items", (o) => html`${o.lines[0]?.description}${o.lines.length > 1 && html`<span class="sub">and ${o.lines.length - 1} more</span>`}`],
  ["Amount", (o) => money(o.grand_total), "num"], ["State", orderState],
];

async function homeTab(view) {
  const me = await view.get("/home");
  view.show(html`${welcome(me)}${figures([[me.balance < 0 ? "You have in credit" : "Your balance", money(Math.abs(me.balance)), me.overdue > 0 ? `${money(me.overdue)} is overdue` : "Nothing is overdue", me.overdue > 0], ["Open orders", me.open_count], ["Quotes to answer", me.quotes_waiting]])}
    ${me.quotes_waiting > 0 && html`<section class="card row between wrap gap-12"><div><b>${me.quotes_waiting === 1 ? "A quote is" : `${me.quotes_waiting} quotes are`} waiting for your answer.</b></div>${button("See quotes", "quotes", {}, "primary")}</section>`}
    ${card("To pay", table(invoiceColumns, me.invoices_due, "You have paid everything. Thank you."), { actions: button("All invoices", "invoices") })}
    ${card("Open orders", table(orderColumns, me.open_orders, "No open orders."), { actions: button("Ask for help", "help") })}`);
  view.actions = { quotes: () => view.jump("quotes", quotesTab), invoices: () => view.jump("invoices", invoicesTab), help: () => view.jump("help", helpTab), order: (a) => view.jump("orders", ordersTab, a) };
}

const lineTable = (lines, extra = []) => table([["Item", (l) => l.description], ["Quantity", (l) => qty(l.qty), "num"], ...extra, ["Price", (l) => money(l.unit_price), "num"], ["GST", (l) => `${qty(l.tax_rate)}%`, "num"], ["Amount", (l) => money(l.line_total), "num"]], lines);

async function quotesTab(view, { id } = {}) {
  const { quotes } = await view.get("/quotes");
  const q = quotes.find((x) => x.id === id);
  if (q) {
    view.show(html`<section class="card"><div class="card-head"><div><h3>Quote ${q.quote_no}</h3><p>${date(q.created_at)}</p></div><div class="actions">${button("All quotes", "back")}${printed("quotation", q.id, "Print", "btn sm")}${q.can_reply && html`${button("Decline", "decline")}${button("Accept quote", "accept", {}, "primary")}`}</div></div>
      ${facts([["Total with GST", html`<b>${money(q.grand_total)}</b>`], ["Discount", q.discount_pct > 0 && `${qty(q.discount_pct)}%`], ["Valid until", date(q.valid_until)], ["State", quoteState(q)], ["Answered by", q.reply && `${q.reply.replied_by}, ${date(q.reply.created_at)}`], ["Your note", q.reply?.note]])}
      ${lineTable(q.lines)}</section>`);
    const answer = (response, title, note, submit) => openForm({ title, note, submit, fields: [{ name: "note", label: "Anything to add", type: "textarea", wide: true }], onSubmit: (d) => view.post(`/quotes/${q.id}/reply`, { response, ...d }).then(view.reload) });
    view.actions = {
      back: () => view.go(quotesTab),
      accept: () => answer("accepted", `Accept quote ${q.quote_no}?`, `${money(q.grand_total)} with GST. This tells us to go ahead.`, "Accept quote"),
      decline: () => answer("rejected", `Decline quote ${q.quote_no}?`, "Tell us why, so we can make you a better one.", "Decline"),
    };
    return;
  }
  view.show(card("Quotes", table([["Quote", (x) => button(x.quote_no, "open", { id: x.id })], ["Date", (x) => date(x.created_at)], ["Valid until", (x) => date(x.valid_until) || "–"], ["Amount", (x) => money(x.grand_total), "num"], ["State", quoteState]], quotes, { empty: empty("No quotes yet."), search: "Find a quote" })));
  view.actions = { open: (a) => view.go(quotesTab, a) };
}

async function ordersTab(view, { id } = {}) {
  const { orders } = await view.get("/orders");
  const o = orders.find((x) => x.id === id);
  if (o) {
    view.show(html`<section class="card"><div class="card-head"><div><h3>Order ${o.order_no}</h3><p>${date(o.order_date)}</p></div><div class="actions">${button("All orders", "back")}${button("Ask about it", "ask")}</div></div>
        ${facts([["State", orderState(o)], ["Total with GST", money(o.grand_total)]])}${lineTable(o.lines, [["Sent", (l) => qty(l.delivered_qty), "num"]])}</section>
      ${card("Deliveries", table([["Challan", (s) => s.challan_no], ["Sent on", (s) => date(s.dispatch_date)], ["Transport", (s) => s.carrier || "–"], ["Vehicle or LR no.", (s) => s.tracking_no || "–"]], o.shipments, "Nothing sent yet."))}`);
    view.actions = { back: () => view.go(ordersTab), ask: () => askForm(view, `About order ${o.order_no}`) };
    return;
  }
  view.show(card("Orders", table(orderColumns, orders, { empty: empty("No orders yet."), search: "Find an order" })));
  view.actions = { order: (a) => view.go(ordersTab, a) };
}

async function invoicesTab(view) {
  const { invoices } = await view.get("/invoices");
  view.show(card("Invoices", table(invoiceColumns, invoices, { empty: empty("No invoices yet."), search: "Find an invoice", export: "Invoices" }), { note: "Open an invoice to print it or save it as a PDF." }));
}

async function statementTab(view, range = {}) {
  const [s, me] = await Promise.all([view.get(`/statement?${new URLSearchParams(range)}`), view.get("/home")]);
  const lines = s.from ? [{ date: s.from, what: "Balance brought forward", number: "", added: 0, taken_off: 0, balance: s.opening }, ...s.lines] : s.lines;
  const amount = (v) => (v ? money(v) : "");
  const body = table([["Date", (l) => date(l.date)], ["What", (l) => html`${l.what}<span class="sub">${l.number}</span>`], ["Added", (l) => amount(l.added), "num"], ["Taken off", (l) => amount(l.taken_off), "num"], ["Balance", (l) => money(l.balance), "num"]], lines, "Nothing in this period.");
  view.show(card("Account statement", html`<form class="row wrap gap-12 period"><label>From<input type="date" name="from" value="${s.from}"></label><label>To<input type="date" name="to" value="${s.to}"></label>${button("Show", "period")}</form>
    ${facts([[s.closing < 0 ? "In credit" : "Balance", html`<b>${money(Math.abs(s.closing))}</b>`]])}${body}`, { actions: button("Print", "print", {}, "primary") }));
  const form = view.root.querySelector("form");
  form.onsubmit = (e) => { e.preventDefault(); view.actions.period(); };
  view.actions = {
    period: () => view.go(statementTab, Object.fromEntries(["from", "to"].map((k) => [k, form[k].value]).filter(([, v]) => v))),
    print: () => openSheet(html`<header><div><h2>${me.company.name}</h2><div>${me.company.address}</div>${me.company.gstin && html`<div>GSTIN ${me.company.gstin}</div>`}</div><div><h2>Account statement</h2><div>${s.from ? date(s.from) : "All dates"} to ${date(s.to || today())}</div></div></header>
      <div class="parties"><div><b>${me.party}</b>${me.party_gstin && html`<div>GSTIN ${me.party_gstin}</div>`}</div><div>${s.closing < 0 ? "In credit" : "Balance"}<br><b>${money(Math.abs(s.closing))}</b></div></div>${body}`),
  };
}

const askForm = (view, subject = "") => openForm({
  title: "Ask for help", submit: "Send", values: { subject, priority: "normal" },
  fields: [{ name: "subject", label: "What is it about", required: true, wide: true }, { name: "description", label: "Tell us more", type: "textarea", required: true, wide: true }, { name: "priority", label: "How urgent", type: "select", required: true, options: [["low", "Not urgent"], ["normal", "Normal"], ["high", "Soon"], ["urgent", "Work has stopped"]] }],
  onSubmit: async (d) => { const t = await view.post("/tickets", d); view.toast(`Sent. Your number is ${t.number}`); await view.jump("help", helpTab, { id: t.id }); },
});
const TICKET_DONE = ["closed", "resolved", "cancelled"];
const ticketState = (t) => (TICKET_DONE.includes(t.status) ? badge("closed", t.status === "resolved" ? "Solved" : "Closed") : badge("open", "Open"));

async function helpTab(view, { id } = {}) {
  if (id) {
    const t = await view.get(`/tickets/${id}`);
    view.show(html`<section class="card"><div class="card-head"><div><h3>${t.subject}</h3><p>${t.number}</p></div><div class="actions">${button("All requests", "back")}${ticketState(t)}</div></div>
      <ol class="talk"><li class="mine"><div class="by"><b>You</b> ${dateTime(t.created_at)}</div><p>${t.description}</p></li>${t.messages.map((m) => html`<li class="${m.from_customer && "mine"}"><div class="by"><b>${m.author}</b> ${dateTime(m.created_at)}</div><p>${m.text}</p></li>`)}</ol>
      <form><label>${TICKET_DONE.includes(t.status) ? "Still not right? Write to open it again" : "Write a message"}<textarea name="text" rows="3" required></textarea></label>${button("Send", "send", {}, "primary")}</form></section>`);
    const form = view.root.querySelector("form");
    view.actions = { back: () => view.go(helpTab), send: async () => { if (form.reportValidity()) { await view.post(`/tickets/${id}/reply`, { text: form.text.value }); await view.reload(); } } };
    return;
  }
  const { tickets } = await view.get("/tickets");
  const ask = button("Ask for help", "ask", {}, "primary");
  view.show(card("Your requests", table([["Request", (t) => html`${button(t.subject, "open", { id: t.id })}<span class="sub">${t.number}</span>`], ["Sent", (t) => dateTime(t.created_at)], ["Last change", (t) => dateTime(t.updated_at)], ["State", ticketState]], tickets,
    { empty: empty("Something broken, missing or unclear? Tell us here and follow the answer.", ask, "chat") }), { actions: tickets.length > 0 && ask }));
  view.actions = { ask: () => askForm(view), open: (a) => view.go(helpTab, a) };
}

export const CUSTOMER_TABS = [["home", "Home", homeTab], ["quotes", "Quotes", quotesTab], ["orders", "Orders", ordersTab], ["invoices", "Invoices", invoicesTab], ["statement", "Statement", statementTab], ["help", "Help", helpTab], ["documents", "Documents", documentsTab]];
