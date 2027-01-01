// Enquiries and deals: from the first question to the customer's purchase order.
import { can, state } from "./api.js";
import { GSTIN, STATES, whatsApp } from "./india.js";
import { inUse } from "./order_lines.js";
import { badge, button, card, changed, date, empty, facts, figures, html, money, openForm, qty, rupees, sentence, table, today } from "./ui.js";

const write = () => can("sales.write");
const STAGES = { prospecting: "Need identified", qualification: "Solution found", proposal: "Samples and trial", negotiation: "Price and terms", won: "PO received", lost: "Lost" };
const OPEN = Object.keys(STAGES).filter((s) => !["won", "lost"].includes(s));
const KINDS = { sample: "Sample", data_sheet: "Data sheet", trial: "Trial at the customer" };
const RESULTS = { waiting: ["pending", "Waiting"], passed: ["ok", "It worked"], failed: ["critical", "It did not work"] };
const SOURCES = [["referral", "Someone referred them"], ["web", "Website"], ["email", "Email"], ["campaign", "Advert or fair"], ["manual", "Walked in or called"]];
const inDays = (n) => new Date(Date.now() + n * 86400000).toLocaleDateString("en-CA");
const title = (d) => d.title.replace(/^Deal - /, "");
const each = (v) => money(Number(v) || 0);
const number = (v) => (Number(v) ? Number(v) : "");
const path = (id, rest = "") => `/crm/opportunities/${id}${rest}`;
const overdue = (t) => t.follow_up_on && t.follow_up_on <= today();

const needFields = (items) => [
  { name: "application", label: "What do they need it for?", type: "textarea", wide: true, placeholder: "For example: sealing cartons that stand in a cold store" },
  { name: "item_id", label: "Your product", type: "select", blank: "Not decided, or a new one", options: items.map((i) => [i.id, i.name]) }, { name: "product_name", label: "Or the name of a new product" },
  { name: "qty", label: "Quantity", type: "number" }, { name: "target_price", label: "Price each they expect ₹, before GST", type: "number" }, { name: "needed_by", label: "Needed by", type: "date" },
];

// ── All deals ───────────────────────────────────────────────────────────
export const dealScreens = (screens) => {
  async function dealsTab(view) {
    if (view.query.deal) return view.go(dealScreen, view.query.deal); // from the Leads module
    const [{ leads }, { pipeline, summary }] = await Promise.all([view.get("/crm/leads"), view.get("/crm/pipeline")]);
    const stages = Object.keys(STAGES).map((s) => [s, pipeline[s] || []]);
    const open = OPEN.flatMap((s) => pipeline[s] || []);
    const waiting = leads.filter((l) => !["converted", "lost"].includes(l.status));
    const planned = (state.bootstrap.nav_items || []).some((n) => n.id === "leads"); // the Leads module follows each one with a plan
    const due = summary.waiting.filter(overdue);
    view.show(html`
      ${figures([["In play", open.length, rupees(open.reduce((s, d) => s + Number(d.value), 0))], ["Samples and trials to ask about", due.length, summary.waiting.length ? `${summary.waiting.length} waiting for an answer` : "None waiting", due.length > 0], ["Won", summary.won, summary.won + summary.lost ? `${Math.round((summary.won / (summary.won + summary.lost)) * 100)}% of closed deals` : ""], ["Lost", summary.lost, summary.reasons[0] && `Most for: ${summary.reasons[0].reason}`]])}
      ${card("Deals", html`<div class="board">${stages.map(([stage, deals]) => html`<section><h4>${STAGES[stage]}<span>${deals.length}</span></h4>${deals.slice(0, OPEN.includes(stage) ? deals.length : 8).map((d) => html`<article role="button" tabindex="0" data-act="deal" data-args="${JSON.stringify({ id: d.id })}"><b>${title(d)}</b><span class="sub">${rupees(d.value)}${OPEN.includes(stage) && `, ${d.probability_pct}% likely`}${stage === "lost" && d.lost_reason && html`<br>${d.lost_reason}`}${OPEN.includes(stage) && d.needed_by && html`<br>Needed by ${date(d.needed_by)}`}</span></article>`)}${!OPEN.includes(stage) && deals.length > 8 && html`<p class="muted small">and ${deals.length - 8} earlier</p>`}</section>`)}</div>`,
        { note: "Open a deal to note samples, quote, or enter the purchase order", actions: write() && button("New enquiry", "create", {}, "primary") })}
      ${summary.waiting.length > 0 && card("Waiting for an answer", table([["Customer", (t) => button(title(t), "deal", { id: t.opportunity_id })], ["What", (t) => html`${t.description}<span class="sub">${KINDS[t.kind]}</span>`], ["Sent", (t) => date(t.sent_on)], ["Ask on", (t) => html`<span class="${overdue(t) && "late"}">${date(t.follow_up_on) || "–"}</span>`]], summary.waiting, ""))}
      ${summary.reasons.length > 0 && card("Why deals were lost", table([["Reason", (r) => r.reason], ["Deals", (r) => r.deals, "num"], ["Worth", (r) => rupees(r.value), "num"]], summary.reasons, ""))}
      ${waiting.length > 0 && planned && html`<p class="muted"><a href="#/module/leads">${waiting.length} ${waiting.length === 1 ? "lead is" : "leads are"} not a deal yet</a></p>`}
      ${waiting.length > 0 && !planned && card("Enquiries that are not deals yet", table([
        ["Name", (l) => html`<b>${l.name}</b><span class="sub">${l.company_name}</span>`], ["Contact", (l) => html`${l.phone && html`<a href="tel:${l.phone}">${l.phone}</a>`}<span class="sub">${l.email}</span>`], ["Came from", (l) => sentence(l.source)], ["Worth about", (l) => rupees(l.estimated_value), "num"], ["", (l) => write() && button("Make it a deal", "convert", { id: l.id }), "do"],
      ], waiting, { search: "Find an enquiry", export: "Enquiries" }))}`);
    view.actions = {
      deal: ({ id }) => view.go(dealScreen, id),
      convert: async ({ id }) => view.go(dealScreen, (await view.post(`/crm/leads/${id}/convert`)).id),
      create: async () => {
        const [{ customers }, { items }] = await Promise.all([view.get("/sales/customers"), view.api("/api/v1/inventory/items")]);
        openForm({
          title: "New enquiry", submit: "Save enquiry", note: "Whatever you type here is used for the quote and the order later.",
          fields: [{ name: "customer_id", label: "Customer", type: "select", blank: "Someone new", options: inUse(customers).map((c) => [c.id, c.name]) }, { name: "company_name", label: "Business, if new" }, { name: "name", label: "Who asked?" }, { name: "phone", label: "Phone", type: "tel" }, { name: "email", label: "Email", type: "email" },
            { name: "source", label: "Came from", type: "select", required: true, value: "referral", options: SOURCES }, ...needFields(inUse(items).filter((i) => Number(i.can_be_sold)))],
          onSubmit: async (d) => {
            if (!d.customer_id && !d.company_name && !d.name) throw new Error("Choose a customer, or type who asked.");
            view.go(dealScreen, (await view.post("/crm/opportunities", d)).id);
          },
        });
      },
    };
  }

  // ── One deal ──────────────────────────────────────────────────────────
  function promiseCard(d) {
    const p = d.promise;
    if (!p.ok) return card("Can we make it?", empty(p.why));
    const margin = p.margin_pct === null ? "–" : `${rupees(p.margin * Number(d.qty))}, ${qty(Math.round(p.margin_pct * 10) / 10)}%`;
    return card("Can we make it?", html`${facts([
      ["Can go on", html`<b>${date(p.ready)}</b>${p.in_time !== null && html` ${p.in_time ? badge("ok", "In time") : badge("critical", `Wanted by ${date(d.needed_by)}`)}`}`], ["From the store", Number(p.from_stock) > 0 && qty(p.from_stock)],
      ["Costs you, each", p.unit_cost ? each(p.unit_cost) : "No cost known yet"], ["Price, each", each(p.price)], ["Left over", p.unit_cost ? html`<span class="${p.margin < 0 && "late"}">${margin}</span>` : ""],
    ])}${p.held_up.length > 0 && html`<h4>What sets the date</h4><ul>${p.held_up.map((x) => html`<li>${x}</li>`)}</ul>`}`, { note: `For ${qty(d.qty)} ${d.item.uom}, after the orders of the next four weeks. They keep their dates, and nothing is set aside` });
  }

  async function dealScreen(view, id) {
    const d = await view.get(path(id));
    const open = OPEN.includes(d.stage);
    const may = write() && open;
    const who = d.customer || d.lead || {};
    const product = d.item?.name || d.product_name;
    const quotes = d.quotes.filter((q) => !q.order_id && q.status !== "project" && !["pending", "rejected"].includes(q.approval_status));
    const chat = open && whatsApp(who.phone, `Hello, this is ${state.bootstrap.company.name} about your enquiry${product ? ` for ${product}` : ""}.`);
    view.show(html`
      <section class="card"><div class="card-head"><div><h3>${title(d)}</h3><p>${d.lead?.name && d.lead.name !== title(d) ? `${d.lead.name} ` : ""}${badge(d.stage === "won" ? "ok" : d.stage === "lost" ? "rejected" : "info", STAGES[d.stage])}</p></div>
        <div class="actions">${button("All deals", "back")}${chat && html`<a class="btn sm" href="${chat}" target="_blank" rel="noopener">WhatsApp</a>`}${may && html`${button("Change", "edit")}${button("Lost", "lost")}${button("Purchase order received", "po", {}, "primary")}`}${write() && d.stage === "lost" && button("Open it again", "reopen")}${d.order && button(`Open ${d.order.order_no}`, "order", {}, "primary")}</div></div>
        ${facts([["Needed for", d.application], ["Product", product && html`${product}${!d.item && html` ${badge("draft", "New")}`}`], ["Quantity", Number(d.qty) > 0 && `${qty(d.qty)} ${d.item?.uom || d.uom}`], ["Price they expect", Number(d.target_price) > 0 && each(d.target_price)], ["Needed by", date(d.needed_by)], ["Worth", rupees(d.value)], ["Chance of winning", open && `${d.probability_pct}%`],
          ["Phone", who.phone && html`<a href="tel:${who.phone}">${who.phone}</a>`], ["Email", who.email], ["Why it was lost", d.stage === "lost" && d.lost_reason], ["Their PO", d.order?.customer_po_no], ["Closed", date(d.closed_at)]])}</section>
      ${open && promiseCard(d)}
      ${card("Samples, data sheets and trials", table([
        ["What", (t) => html`<b>${t.description}</b><span class="sub">${KINDS[t.kind]}${t.qty && `, ${t.qty}`}</span>`], ["Sent", (t) => date(t.sent_on)], ["Ask on", (t) => (t.result === "waiting" && t.follow_up_on ? html`<span class="${overdue(t) && "late"}">${date(t.follow_up_on)}</span>` : "–")],
        ["Result", (t) => html`${t.kind === "data_sheet" && t.result === "waiting" ? "Sent" : badge(...RESULTS[t.result])}<span class="sub">${t.remarks}</span>`], ["", (t) => may && t.kind !== "data_sheet" && button("Enter the result", "result", { id: t.id }), "do"],
      ], d.trials, "Nothing sent yet."), { actions: may && button("Note what was sent", "trial") })}
      ${card("Quotes", table([["Quote", (q) => button(q.quote_no, "quoted", { id: q.id })], ["Date", (q) => date(q.created_at)], ["Quantity", (q) => qty(q.lines[0]?.qty), "num"], ["Price each", (q) => each(q.lines[0]?.unit_price), "num"], ["Total with GST", (q) => each(q.grand_total), "num"], ["Status", (q) => (q.order_id ? badge("converted", "Became an order") : q.approval_status === "pending" ? badge("pending", "Discount needs approval") : badge("sent", "Sent"))]],
        d.quotes, "No quote yet. You can make one at any stage."), { actions: may && button("Make a quote", "quote") })}`);

    const newOnes = [
      ...(d.customer ? [] : [{ heading: `${title(d)} becomes a customer` }, { name: "state_code", label: "State", type: "select", required: true, value: state.bootstrap.company.state_code, options: STATES, help: "Decides CGST and SGST, or IGST" }, { name: "gstin", label: "GSTIN", ...GSTIN }]),
      ...(d.item ? [] : [{ heading: `${d.product_name || "The product"} becomes one of your products` }, { name: "tax_rate", label: "GST %", type: "number", value: 18, required: true }, { name: "hsn_sac", label: "HSN code" }]),
    ];
    const deal = [{ name: "qty", label: "Quantity", type: "number", required: true, value: number(d.qty) }, { name: "unit_price", label: "Price ₹ each, before GST", type: "number", required: true, value: number(d.target_price) || number(d.item?.selling_price) }];
    const known = () => { if (!d.item && !d.product_name) throw new Error("Choose the product first, under Change."); };
    view.actions = {
      back: () => view.go(dealsTab), order: () => view.jump("orders", screens.order, d.order.id), quoted: ({ id: q }) => view.jump("quotes", screens.quote, q),
      edit: async () => {
        const { items } = await view.api("/api/v1/inventory/items");
        const fields = [{ name: "stage", label: "Stage", type: "select", required: true, options: OPEN.map((s) => [s, STAGES[s]]) }, { name: "probability_pct", label: "Chance of winning, %", type: "number" }, { name: "value", label: "Worth ₹", type: "number" }, { name: "expected_close_date", label: "Answer expected by", type: "date" }, ...needFields(inUse(items).filter((i) => Number(i.can_be_sold)))];
        const values = { ...d, value: Number(d.value), qty: number(d.qty), target_price: number(d.target_price) };
        openForm({ title: title(d), fields, values, onSubmit: (data) => view.patch(path(id), changed(fields, values, data)).then(view.reload) });
      },
      lost: () => openForm({ title: "Why was it lost?", submit: "Mark as lost", fields: [{ name: "lost_reason", label: "Reason", required: true, wide: true, placeholder: "For example: price, delivery too late, sample failed" }], onSubmit: (data) => view.patch(path(id), { stage: "lost", ...data }).then(view.reload) }),
      reopen: () => view.patch(path(id), { stage: "negotiation", probability_pct: 25 }).then(view.reload),
      trial: () => openForm({
        title: "What was sent?", fields: [{ name: "kind", label: "Kind", type: "select", required: true, value: "sample", options: Object.entries(KINDS) }, { name: "description", label: "What exactly", required: true, value: product || "" }, { name: "qty", label: "How much" }, { name: "sent_on", label: "Sent on", type: "date", required: true, value: today() }, { name: "follow_up_on", label: "Ask how it went on", type: "date", value: inDays(7) }],
        onSubmit: (data) => view.post(path(id, "/trials"), data).then(view.reload),
      }),
      result: ({ id: t }) => openForm({
        title: "How did it go?", values: d.trials.find((x) => x.id === t), fields: [{ name: "result", label: "Result", type: "select", required: true, options: Object.entries(RESULTS).map(([k, [, label]]) => [k, label]) }, { name: "remarks", label: "What they said", type: "textarea", wide: true }],
        onSubmit: (data) => view.post(path(id, `/trials/${t}`), data).then(view.reload),
      }),
      quote: () => {
        known();
        openForm({
          title: `Quote for ${title(d)}`, submit: "Save quote", fields: [...deal, { name: "discount_pct", label: "Discount %", type: "number", value: 0, help: "15% or more needs approval" }, { name: "valid_until", label: "Valid until", type: "date", value: inDays(15) }, ...newOnes],
          onSubmit: async (data) => { const q = await view.post(path(id, "/quote"), data); view.toast(`${q.quote_no} saved`); view.jump("quotes", screens.quote, q.id); },
        });
      },
      po: () => {
        known();
        const terms = [{ name: "customer_po_no", label: "Their PO number", required: true }, { name: "customer_po_date", label: "Date of their PO", type: "date", value: today() }, { name: "deliver_by", label: "Promised delivery", type: "date", value: d.needed_by || (d.promise.ok ? d.promise.ready : ""), help: d.promise.ok ? `It can go on ${date(d.promise.ready)}` : "" }, { name: "non_cancellable", label: "Non-cancellable: the customer agreed in writing to take it", type: "checkbox" }];
        const quoted = quotes[0];
        openForm({
          title: "Purchase order received", submit: "Confirm order", note: quoted ? `The order is made from ${quoted.quote_no}, ${money(quoted.grand_total)} with GST, and the deal is closed as won.` : "This makes the sales order and closes the deal as won.",
          fields: [...terms, ...(quoted ? (quotes.length > 1 ? [{ name: "quote_id", label: "Which quote", type: "select", required: true, value: quoted.id, options: quotes.map((q) => [q.id, `${q.quote_no}, ${money(q.grand_total)}`]) }] : []) : [...deal, ...newOnes])],
          onSubmit: async (data) => { const o = await view.post(path(id, "/po"), { quote_id: quoted?.id, ...data }); view.toast(`${o.order_no} confirmed, deal won`); view.jump("orders", screens.order, o.id); },
        });
      },
    };
  }
  return dealsTab;
};
