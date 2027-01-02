import { can, state } from "/js/api.js";
import { badge, button, card, confirmAction, date, dateTime, empty, figures, html, icon, money, openForm, qty, table, today } from "/js/ui.js";
import { saveFile } from "./files.js";

const address = () => `${location.origin}/modules/dms_portals/portal.html`;
const offNote = (settings) => !settings.customer_on && !settings.supplier_on && html`<div class="note">The portals are switched off, so nobody outside can sign in.${can("dms.admin") && " Switch them on under Settings."}</div>`;

// ── What customers and suppliers sent ───────────────────────────────────
export async function waitingTab(view) {
  const [w, settings] = await Promise.all([view.get("/portals/waiting"), view.get("/portals/settings")]);
  const buys = can("procurement.write");
  const invoices = w.invoices.filter((i) => i.status === "submitted");
  const requests = w.requests.filter((r) => r.status === "open");
  const coming = w.shipments.filter((s) => s.status === "on_the_way");
  const questions = w.order_replies.filter((r) => r.response === "question");
  const nothing = ![w.invoices, w.requests, w.shipments, w.order_replies, w.quote_replies].some((l) => l.length);
  view.show(html`${offNote(settings)}
    ${nothing ? html`<section class="card">${empty("Quotes answered, help asked for, shipments and invoices sent by customers and suppliers will show up here.", button("Invite someone", "logins", {}, "primary"), "users")}</section>` : html`
    ${figures([["Invoices to check", invoices.length], ["Customers waiting for an answer", requests.length], ["Shipments on the way", coming.length], ["Questions on orders", questions.length]])}
    ${w.invoices.length > 0 && card("Invoices from suppliers", table([
      ["Invoice", (i) => html`${i.invoice_no}<span class="sub">${date(i.invoice_date)}</span>`], ["Supplier", (i) => html`${i.supplier}<span class="sub">${i.po_no}</span>`], ["Amount", (i) => money(i.amount), "num"],
      ["State", (i) => html`${badge(i.status === "submitted" ? "pending" : i.status, i.status === "submitted" ? "To check" : i.status)}${i.status === "submitted" && !i.receipts.length && html`<span class="sub">Goods not received yet</span>`}${i.reason && html`<span class="sub">${i.reason}</span>`}`],
      ["", (i) => html`${i.document_id && button("File", "file", { id: i.document_id })}${buys && i.status === "submitted" && html` ${button("Refuse", "refuse", { id: i.id })} ${i.receipts.length > 0 && button("Make the bill", "accept", { id: i.id })}`}`, "do"],
    ], w.invoices))}
    ${w.requests.length > 0 && card("Help asked for by customers", table([
      ["Request", (r) => html`${r.subject}<span class="sub">${r.number}</span>`], ["Customer", (r) => r.customer], ["Urgency", (r) => badge(r.priority === "urgent" ? "critical" : r.priority === "high" ? "pending" : "draft", r.priority)],
      ["Last message", (r) => dateTime(r.updated_at)], ["State", (r) => badge(r.status)], ["", (r) => button(r.status === "open" ? "Answer" : "Read", "request", { id: r.id }), "do"],
    ], w.requests))}
    ${w.shipments.length > 0 && card("Shipments from suppliers", table([
      ["Notice", (s) => html`${s.asn_no}<span class="sub">${s.po_no}</span>`], ["Supplier", (s) => s.supplier], ["Goods", (s) => s.lines.map((l) => html`<div>${qty(l.qty)} × ${l.description}</div>`)], ["Expected", (s) => html`${date(s.arrival_date)}${s.status === "on_the_way" && s.arrival_date < today() && html`<span class="sub late">Late</span>`}`],
      ["Transport", (s) => html`${s.carrier || "–"}<span class="sub">${s.tracking_no}</span>`], ["State", (s) => badge(s.status === "arrived" ? "received" : "in_progress", s.status === "arrived" ? "Arrived" : "On the way")], ["", (s) => s.status === "on_the_way" && button("Mark as arrived", "arrived", { id: s.id }), "do"],
    ], w.shipments), { note: "Stock changes only when you receive the goods under Purchases. That also marks the shipment as arrived." })}
    <div class="grid-2">
    ${w.order_replies.length > 0 && card("Answers to purchase orders", table([
      ["Order", (r) => html`${r.po_no}<span class="sub">${r.supplier}</span>`], ["Answer", (r) => html`${badge(r.response === "accepted" ? "accepted" : "pending", r.response === "accepted" ? "Accepted" : "Question")}${r.note && html`<span class="sub">${r.note}</span>`}`],
      ["Will deliver", (r) => html`${date(r.promised_date) || "–"}${r.promised_date && r.expected_date && r.promised_date > r.expected_date && html`<span class="sub late">You asked for ${date(r.expected_date)}</span>`}`],
    ], w.order_replies))}
    ${w.quote_replies.length > 0 && card("Answers to quotes", table([
      ["Quote", (r) => html`${r.quote_no}<span class="sub">${r.customer}</span>`], ["Amount", (r) => money(r.amount), "num"], ["Answer", (r) => html`${badge(r.response, r.response === "accepted" ? "Accepted" : "Declined")}${r.note && html`<span class="sub">${r.note}</span>`}`], ["", (r) => html`<a class="btn sm" href="#/sales/quotes?q=${r.quote_no}">Open</a>`, "do"],
    ], w.quote_replies))}</div>`}`);
  const find = (id) => w.invoices.find((i) => i.id === id);
  view.actions = {
    logins: () => view.jump("logins", loginsTab),
    file: async ({ id }) => saveFile(await view.get(`/documents/${id}/file`)),
    arrived: ({ id }) => view.post(`/portals/shipments/${id}/arrived`).then(view.reload),
    request: ({ id }) => view.go(requestScreen, { id }),
    refuse: ({ id }) => openForm({ title: `Refuse invoice ${find(id).invoice_no}?`, submit: "Refuse", fields: [{ name: "reason", label: "Why", type: "textarea", wide: true, required: true, help: "The supplier will see this" }], onSubmit: (d) => view.post(`/portals/invoices/${id}/reject`, d).then(view.reload) }),
    accept: ({ id }) => {
      const i = find(id);
      openForm({
        title: `Make a bill from ${i.invoice_no}`, note: `${i.supplier} asks for ${money(i.amount)} on ${i.po_no}.`, submit: "Make the bill",
        fields: [{ name: "grn_id", label: "Goods received", type: "select", required: true, wide: true, options: i.receipts.map((r) => [r.id, `${r.grn_no}, ${date(r.receipt_date)}, worth ${money(r.expected)}`]) }, { name: "tds_rate", label: "TDS to hold back, %", type: "number" }, { name: "accept_difference", label: "Go on even if the amounts differ", type: "checkbox" }],
        values: { grn_id: i.receipts.length === 1 ? i.receipts[0].id : "" },
        onSubmit: async (d) => {
          const bill = await view.post(`/portals/invoices/${id}/accept`, d);
          view.toast(`Bill ${bill.bill_no} made, due ${date(bill.due_date)}`);
          await view.reload();
        },
      });
    },
  };
}

async function requestScreen(view, { id }) {
  const r = await view.get(`/portals/requests/${id}`);
  view.show(html`<section class="card"><div class="card-head"><div><h3>${r.subject}</h3><p>${r.customer}, ${r.number}</p></div><div class="actions">${button("Back", "back")}${badge(r.status)}</div></div>
    <ol class="talk"><li><div class="by"><b>${r.customer}</b> ${dateTime(r.created_at)}</div><p>${r.description}</p></li>
      ${r.messages.map((m) => html`<li class="${!m.from_customer && "mine"}"><div class="by"><b>${m.author}</b> ${dateTime(m.created_at)}</div><p>${m.text}</p></li>`)}</ol>
    <form><label>Your answer<textarea name="text" rows="3" required></textarea></label><div class="actions">${button("Send answer", "send", {}, "primary")}${button("Send and close", "send", { close: true })}</div></form></section>`);
  const form = view.root.querySelector("form");
  view.actions = {
    back: () => view.go(waitingTab),
    send: async ({ close }) => { if (form.reportValidity()) { await view.post(`/portals/requests/${id}/reply`, { text: form.text.value, close }); await view.reload(); } },
  };
}

// ── Price requests ──────────────────────────────────────────────────────
export async function pricesTab(view) {
  const { requests, suppliers, items } = await view.get("/portals/prices");
  const buys = can("procurement.write");
  const add = buys && button("Ask for prices", "ask", {}, "primary");
  const { request, id: wanted } = view.query;
  const answered = (r) => r.asked.filter((a) => a.status !== "invited").length;
  view.show(html`${card("Price requests", table([
    ["Request", (r) => html`${button(r.rfq_no, "open", { id: r.id })}<span class="sub">${r.title}</span>`], ["Items", (r) => r.items.map((i) => html`<div>${qty(i.qty)} ${i.uom} ${i.name}</div>`)], ["Answers", (r) => (r.asked.length ? `${answered(r)} of ${r.asked.length}` : `${r.prices.length}`), "num"],
    ["Answer by", (r) => date(r.reply_by) || "–"], ["State", (r) => badge(r.status === "awarded" ? "completed" : r.status === "closed" ? "closed" : "open", r.status === "awarded" ? "Supplier chosen" : r.status)],
  ], requests, { empty: empty("Ask several suppliers for a price at once. They answer on their portal, and you compare the totals side by side.", add, "truck"), search: "Find a request" }), { actions: requests.length > 0 && add })}`);
  view.actions = {
    open: ({ id = wanted }) => view.go(priceScreen, { id }),
    /** With ?request=, everything still to buy for an approved purchase request is filled in. */
    ask: async () => {
      const from = request && (await view.api("/api/v1/procurement/requisitions")).requisitions.find((r) => r.id === request);
      return askForm(from);
    },
  };
  const askForm = (from) => openForm({
    title: "Ask suppliers for prices", submit: "Send request", note: from && `For purchase request ${from.req_no}`, values: from ? { title: from.note || from.req_no, items: from.items.filter((i) => i.left > 0).map((i) => ({ item_id: i.item_id, qty: i.left, note: i.note })) } : {},
    fields: [{ name: "title", label: "What is it for", required: true, placeholder: "Stock for next month", wide: true }, { name: "reply_by", label: "Answer by", type: "date" }, { heading: "Ask these suppliers" },
      ...suppliers.map((s, i) => ({ name: `s${i}`, label: s.has_login ? s.name : `${s.name} (no portal login yet)`, type: "checkbox" })),
      { name: "items", label: "Items", rows: [{ name: "item_id", label: "Item", type: "select", required: true, lead: true, options: items.map((i) => [i.id, `${i.name} (${i.uom})`]) }, { name: "qty", label: "Quantity", type: "number", required: true }, { name: "note", label: "Note" }] }],
    onSubmit: async (d) => {
      const { id } = await view.post("/portals/prices", { title: d.title, reply_by: d.reply_by, items: d.items, requisition_id: from?.id, vendor_ids: suppliers.filter((_, i) => d[`s${i}`]).map((s) => s.id) });
      await view.go(priceScreen, { id });
    },
  });
}

async function priceScreen(view, { id }) {
  const r = (await view.get("/portals/prices")).requests.find((x) => x.id === id);
  if (!r) throw new Error("Price request not found.");
  const open = r.status === "open" && can("procurement.write");
  const best = Math.min(...r.prices.map((p) => p.landed_total));
  const silent = r.asked.filter((a) => !r.prices.some((p) => p.vendor_id === a.vendor_id));
  view.show(html`<section class="card"><div class="card-head"><div><h3>${r.rfq_no} · ${r.title}</h3><p>${r.items.map((i) => `${qty(i.qty)} ${i.uom} ${i.name}`).join(", ")}${r.reply_by && `. Answer by ${date(r.reply_by)}`}</p></div>
      <div class="actions">${button("All requests", "back")}${open && button("Close without choosing", "close")}
        ${r.requisition && html`<a class="btn sm" href="#/procurement/requests?do=open&id=${r.requisition.id}">Purchase request ${r.requisition.req_no}</a>`}
        ${r.order && html`<a class="btn sm" href="#/procurement/orders?q=${r.order.po_no}">Order ${r.order.po_no}</a>`}
        ${r.status === "awarded" && !r.order && r.lines.length > 0 && can("procurement.write") && html`<a class="btn sm btn-primary" href="#/procurement/orders?do=fromPrices&rfq=${r.id}">Make the purchase order</a>`}</div></div>
    ${table([
      ["Supplier", (p) => html`${p.vendor_name}${p.vendor_id === r.awarded_vendor_id && html` ${badge("completed", "Chosen")}`}<span class="sub">${p.notes}</span>`], ["Price", (p) => money(p.price), "num"], ["Freight", (p) => money(p.freight), "num"],
      ["Total", (p) => html`<b>${money(p.landed_total)}</b>${p.landed_total === best && r.prices.length > 1 && html`<span class="sub">Lowest</span>`}`, "num"], ["Delivers in", (p) => `${p.lead_time_days} days`, "num"], ["", (p) => open && button("Choose", "choose", { vendor_id: p.vendor_id }), "do"],
    ], r.prices, "No supplier has given a price yet.")}
    ${silent.length > 0 && html`<p class="muted mt-12">${silent.map((a) => `${a.name}: ${a.status === "declined" ? "can't supply this" : "no answer yet"}`).join(". ")}.</p>`}</section>`);
  view.actions = {
    back: () => view.go(pricesTab),
    close: () => confirmAction("Close this request?", "Suppliers can no longer answer it.", "Close", () => view.post(`/portals/prices/${id}/decide`, { decision: "closed" }).then(view.reload)),
    choose: ({ vendor_id }) => {
      const p = r.prices.find((x) => x.vendor_id === vendor_id);
      confirmAction(`Choose ${p.vendor_name}?`, `${money(p.landed_total)} with freight, in ${p.lead_time_days} days. The others will see that the request is closed. Then make the purchase order from here.`, "Choose", () => view.post(`/portals/prices/${id}/decide`, { decision: "awarded", vendor_id }).then(view.reload));
    },
  };
}

// ── Logins ──────────────────────────────────────────────────────────────
const LOGIN = { invited: ["pending", "Invited"], active: ["active", "Active"], disabled: ["inactive", "Switched off"] };

function showLink({ invite, days }, name) {
  const company = state.tenantId === "default" ? "" : `&company=${encodeURIComponent(state.tenantId)}`;
  const link = `${address()}#invite=${invite}${company}`;
  const dialog = document.createElement("dialog");
  dialog.innerHTML = html`<div class="dialog-head"><h3>Send this link to ${name}</h3><p>They choose their own password with it. It works once, for ${days} days, and is shown only now. Anyone who has the link can use it, so send it to them alone.</p></div>
    <div class="dialog-body"><input readonly value="${link}" aria-label="Link"></div>
    <div class="dialog-foot"><button type="button" class="btn btn-primary" data-copy>Copy link</button><a class="btn" target="_blank" rel="noopener" href="https://wa.me/?text=${encodeURIComponent(`Hello ${name}, here is your link to our portal. Choose a password to sign in: ${link}`)}">Send on WhatsApp</a><button type="button" class="btn" data-close>Done</button></div>`;
  document.body.append(dialog);
  const box = dialog.querySelector("input");
  dialog.addEventListener("close", () => dialog.remove());
  dialog.querySelector("[data-close]").onclick = () => dialog.close();
  dialog.querySelector("[data-copy]").onclick = async (e) => {
    box.select();
    try { await navigator.clipboard.writeText(link); } catch { document.execCommand("copy"); }  // clipboard needs https, this does not
    e.target.textContent = "Copied";
  };
  dialog.showModal();
}

export async function loginsTab(view) {
  const { accounts, settings, customers, suppliers } = await view.get("/portals/accounts");
  const portal = `${address()}${state.tenantId === "default" ? "" : `#company=${encodeURIComponent(state.tenantId)}`}`;
  const add = button("Invite someone", "invite", {}, "primary");
  view.show(html`${offNote(settings)}${card("Portal logins", table([
    ["Name", (a) => html`${a.full_name}<span class="sub">${a.email}</span>`], ["Business", (a) => html`${a.party}<span class="sub">${a.kind === "customer" ? "Customer" : "Supplier"}</span>`], ["State", (a) => badge(...LOGIN[a.status])], ["Last signed in", (a) => dateTime(a.last_login_at) || "Never"],
    ["", (a) => html`${button("New link", "renew", { id: a.id })}${a.status !== "disabled" && html` ${button("Switch off", "disable", { id: a.id })}`}`, "do"],
  ], accounts, { empty: empty("Nobody outside has a login yet. Each person you invite sees only their own business.", add, "users"), search: "Find a login" }), { actions: accounts.length > 0 && add, note: html`They sign in at <a href="${portal}" target="_blank" rel="noopener">${address()}</a>. It only works for them if this ERP can be reached from the internet.` })}`);
  const find = (id) => accounts.find((a) => a.id === id);
  view.actions = {
    invite: () => {
      const parties = new Map([...customers.map((p) => [`customer:${p.id}`, { ...p, kind: "customer" }]), ...suppliers.map((p) => [`supplier:${p.id}`, { ...p, kind: "supplier" }])]);
      openForm({
        title: "Invite someone to the portal", submit: "Make a link",
        fields: [{ name: "party", label: "Business", type: "select", required: true, wide: true, options: [...parties].map(([v, p]) => [v, `${p.name} (${p.kind})`]) }, { name: "full_name", label: "Their name", required: true }, { name: "email", label: "Their email", type: "email", required: true, help: "They sign in with it" }],
        onChange: (name, scope) => { if (name === "party") scope.querySelector("[name=email]").value = parties.get(scope.querySelector("[name=party]").value)?.email || ""; },
        onSubmit: async (d) => {
          const [kind, party_id] = d.party.split(":");
          const made = await view.post("/portals/accounts", { kind, party_id, full_name: d.full_name, email: d.email });
          await view.reload();
          showLink(made, d.full_name);
        },
      });
    },
    renew: ({ id }) => confirmAction(`New link for ${find(id).full_name}?`, "Their old password stops working and they are signed out. They choose a new one with the link.", "Make a new link", async () => { const made = await view.post(`/portals/accounts/${id}/link`); await view.reload(); showLink(made, find(id).full_name); }),
    disable: ({ id }) => confirmAction(`Switch off ${find(id).full_name}?`, "They are signed out at once. You can let them back in with a new link.", "Switch off", () => view.post(`/portals/accounts/${id}/disable`).then(view.reload)),
  };
}

// ── Settings ────────────────────────────────────────────────────────────
export async function settingsTab(view) {
  const s = await view.get("/portals/settings");
  const line = (name, title, text) => html`<label class="check big-check"><input type="checkbox" name="${name}" ${s[name] ? html`checked` : ""}><span><b>${title}</b><span class="sub">${text}</span></span></label>`;
  view.show(html`<form class="card settings"><h3>Who can sign in</h3>
    ${s.has_customers && line("customer_on", "Customer portal", "Quotes, orders, deliveries, invoices, their account statement and help requests")}
    ${s.has_suppliers && line("supplier_on", "Supplier portal", "Price requests, purchase orders, shipments, their invoices and payments")}
    <label class="mt-12">Message on their first page<textarea name="welcome" rows="3" placeholder="Call us on any working day between 9:30 and 6.">${s.welcome}</textarea></label>
    <p class="muted mb-12">${icon("shield")} Everyone sees only the records of their own business. Switching a portal off shuts everyone out at once.</p>
    ${button("Save", "save", {}, "primary")}</form>`);
  const form = view.root.querySelector("form");
  form.onsubmit = (e) => e.preventDefault();
  view.actions = { save: async () => { await view.put("/portals/settings", { customer_on: form.customer_on?.checked, supplier_on: form.supplier_on?.checked, welcome: form.welcome.value }); view.toast("Saved"); } };
}
