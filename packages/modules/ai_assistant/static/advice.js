import { can } from "/js/api.js";
import { whatsApp } from "/js/india.js";
import { badge, button, card, date, empty, facts, figures, html, money, openForm, qty, rupees, table } from "/js/ui.js";

const TRUST = { good: ["done", "Reliable"], fair: ["info", "Fair"], rough: ["low", "Rough"] };
const share = (v) => `${(v * 100).toFixed(v > 0 && v < 0.1 ? 1 : 0)}%`;
const days = (n) => `${n} ${n === 1 ? "day" : "days"}`;
const amount = (v) => qty(Math.round(v * 10) / 10);
const inDays = (n) => date(new Date(Date.now() + n * 86400000).toLocaleDateString("en-CA"));

// ── What to buy ─────────────────────────────────────────────────────────
export async function buyingTab(view) {
  const r = await view.get("/buying");
  const buy = r.items.filter((i) => i.buy);
  const late = buy.filter((i) => i.late).length;
  const known = r.items.filter((i) => i.basis === "history").length;
  view.show(html`
    ${figures([["Order now", buy.length, late ? `${late} may run out before the goods arrive` : "", late > 0], ["Would cost about", rupees(r.value), "At the last price paid, before GST"], ["Worked out from real use", `${known} of ${r.items.length}`, "The rest use the level typed on the item"]])}
    ${card("What to buy", table([
      ["Item", (i) => html`${button(i.name, "open", { id: i.id })}<span class="sub">${i.sku}</span>`],
      ["In stock", (i) => html`${qty(i.available)} ${i.uom}${i.on_order > 0 && html`<span class="sub">${qty(i.on_order)} on the way</span>`}`, "num"],
      ["Lasts", (i) => (i.days_left === null ? "Not known" : `About ${days(Math.round(i.days_left))}`), "num"],
      ["Order", (i) => (i.buy ? html`<b>${qty(i.qty)} ${i.uom}</b><span class="sub">${i.supplier || "No supplier yet"}</span>` : i.order_in === null ? "Not yet" : i.order_in > 90 ? "Not for 3 months" : html`Not yet<span class="sub">About ${inDays(i.order_in)}</span>`)],
      ["When", (i) => (i.late ? badge("overdue", "Late already") : i.buy ? badge("pending", "Now") : badge("done", "Enough"))],
      ["How sure", (i) => (i.basis === "history" ? badge(...TRUST[i.demand.trust]) : badge("low", "Little history"))],
    ], r.items, { empty: empty("Nothing to advise on yet. Items appear once they have been bought or have a reorder level."), search: r.items.length > 8 && "Find an item", export: "What to buy" }),
    { actions: buy.length > 0 && can("procurement.write") && button("Make a purchase request", "request", {}, "primary"),
      note: `Worked out by formula from your stock, sales, production and receipts. No AI is used. ${r.made ? `The ${r.made} items you make yourself are under Manufacturing, Planning.` : ""}` })}`);
  view.actions = { open: ({ id }) => view.go(itemScreen, { id }), request: () => requestForm(view, r.items, buy) };
}

function requestForm(view, items, chosen) {
  openForm({
    title: "Purchase request", submit: "Make the request", note: "Change what you like. It goes to Purchases for approval. Nothing is ordered yet.",
    fields: [{ name: "items", label: "Items", rows: [{ name: "item_id", label: "Item", type: "select", required: true, options: items.map((i) => [i.id, `${i.name} (${i.uom})`]) }, { name: "qty", label: "Quantity", type: "number", required: true }] }],
    values: { items: chosen.map((i) => ({ item_id: i.id, qty: i.qty })) },
    live: (d) => html`<span class="muted">About ${rupees(d.items.reduce((sum, w) => sum + (items.find((i) => i.id === w.item_id)?.unit_cost || 0) * Number(w.qty || 0), 0))}</span>`,
    onSubmit: async (d) => { const made = await view.post("/buying/request", d); view.toast(`${made.number} is ready under Purchases`); await view.go(buyingTab); },
  });
}

export async function itemScreen(view, { id }) {
  const r = await view.get("/buying");
  const i = r.items.find((x) => x.id === id);
  if (!i) return view.go(buyingTab);
  const d = i.demand;
  const real = i.basis === "history";
  const back = button("Back", "back");
  view.actions = { back: () => view.go(buyingTab), request: () => requestForm(view, r.items, [i]) };
  const answer = i.buy ? `Order ${qty(i.qty)} ${i.uom} now.` : i.order_in === null ? "Nothing to order now." : `Enough for now. Order again about ${inDays(i.order_in)}.`;
  view.show(html`${card(i.name, html`<p><b>${answer}</b> ${i.late && html`<span class="late">Stock will probably run out before the goods arrive.</span>`}</p>
      ${!real && html`<div class="note">${d.ok ? "Nothing was used in the last weeks." : d.why} ${i.typed_level > 0 ? "So this uses the reorder level typed on the item: order at that level, up to twice as much." : "No reorder level is typed on the item either, so there is no advice."}</div>`}
      ${facts([["Free to use now", `${qty(i.available)} ${i.uom}`], ["Ordered or asked for", i.on_order > 0 && `${qty(i.on_order)} ${i.uom} (${i.orders.join(", ")})`], ["Last supplier", i.supplier], ["Last price", money(i.unit_cost)], ["Level typed on the item", i.typed_level > 0 && qty(i.typed_level)]])}`,
    { actions: html`${back} ${i.buy && can("procurement.write") && button("Make a purchase request", "request", {}, "primary")}`, note: i.sku })}
    ${real && card("How this was worked out", table([["Step", (s) => s[0]], ["From", (s) => s[2]], ["Result", (s) => `${s[1]} ${i.uom}`, "num"]], [
      ["Use in a week", amount(d.per_week), `${d.weeks} full weeks of history, ${d.method}`],
      ["Use until goods arrive", amount(i.during_delivery), `Delivery takes about ${days(Math.round(i.delivery.days))}, ${i.delivery.receipts ? `from the last ${i.delivery.receipts} receipts` : "as typed on the item"}`],
      ["Extra kept for safety", amount(i.safety), `Use can be off by about ${amount(d.spread)} in a week. Enough 19 times out of 20`],
      ["Order when stock reaches", amount(i.order_point), "The two lines above together"],
      ["Order up to", amount(i.order_point + i.cover), `That plus ${r.cover_weeks} weeks of use`],
      ["In stock and on order", amount(i.position), "Now"],
      ...(i.buy ? [["Order", qty(i.qty), "The difference, rounded up"]] : []),
    ]), { note: html`${badge(...TRUST[d.trust])} Tested on the last ${d.tested_on} weeks, each forecast from only the weeks before it${d.miss === null ? "." : `: it was off by ${share(d.miss)} on average.`} It can't know about a big order or a season that hasn't started.` })}`);
}

// ── Late payments ───────────────────────────────────────────────────────
const STAGE = { gentle: ["info", "Gentle"], firm: ["pending", "Firm"], final: ["overdue", "Final"] };
const habit = (h) => (!h.ok ? "Too few paid invoices to say" : h.usual > 0 ? `Usually ${days(h.usual)} late` : "Usually on time");

export async function lateTab(view) {
  const r = await view.get("/late-payments");
  view.show(html`
    ${figures([["Late now", rupees(r.owed), `${r.invoices} invoices`, r.owed > 0], ["Customers to remind", r.customers.length], ["Later than they usually are", r.customers.filter((c) => c.unusual).length, "Worth a phone call"]])}
    ${card("Who to remind first", table([
      ["Customer", (c) => html`<b>${c.name}</b><span class="sub">${habit(c.habit)}${c.habit.ok && `, from ${c.habit.invoices} paid invoices`}</span>`],
      ["Late", (c) => html`${money(c.owed)}${c.credit > 0 && html`<span class="sub">${money(c.credit)} of credit not used yet</span>`}`, "num"],
      ["Oldest", (c) => html`${days(c.days_late)}${c.unusual && html` ${badge("overdue", "Unusual")}`}`],
      ["Invoices", (c) => html`${c.invoices.slice(0, 4).map((i) => html`<a href="#/finance/invoices?q=${i.number}">${i.number}</a> `)}${c.invoices.length > 4 && `and ${c.invoices.length - 4} more`}`],
      ["Tone", (c) => badge(...STAGE[c.tone])], ["", (c) => button("Write reminder", "remind", { id: c.id }), "do"],
    ], r.customers, { empty: empty("Nobody is late. Nothing to do here.", "", "check"), search: r.customers.length > 8 && "Find a customer", export: "Late payments" }),
    { note: "Ordered by amount and days late together. Gentle up to 7 days, firm up to 30, final after that. You send each message yourself." })}`);
  view.actions = { remind: ({ id }) => remind(view, id) };
}

async function remind(view, id) {
  let m = await view.get(`/late-payments/${id}/message`);
  const dialog = openForm({
    title: `Remind ${m.name}`, submit: m.phone ? "Open in WhatsApp" : "Copy the message",
    note: `${m.phone ? "WhatsApp opens with this message. You press send there." : "No phone number is saved for this customer, so copy the message."} ${m.credit > 0 ? `They have ${money(m.credit)} of unused credit. Settle that first.` : ""}`,
    fields: [{ name: "tone", label: "Tone", type: "select", required: true, options: Object.entries(STAGE).map(([k, [, label]]) => [k, label]) }, { name: "language", label: "Language", type: "select", required: true, options: [["en", "English"], ["hi", "Hindi"]] }, { name: "message", label: "Message", type: "textarea", required: true, wide: true }],
    values: { tone: m.tone, language: "en", message: m.message },
    onChange: async (name) => {
      if (name === "message") return;
      const of = (n) => dialog.querySelector(`[name=${n}]`);
      m = await view.get(`/late-payments/${id}/message?${new URLSearchParams({ tone: of("tone").value, language: of("language").value })}`);
      of("message").value = m.message;
    },
    onSubmit: async (d) => {
      const link = whatsApp(m.phone, d.message);
      if (link) window.open(link, "_blank", "noopener");
      else { await navigator.clipboard.writeText(d.message); view.toast("Message copied"); }
    },
  });
  dialog.querySelector("[name=message]").rows = 12;
}

// ── Quality ─────────────────────────────────────────────────────────────
const CHANGE = { worse: ["overdue", "Got worse"], better: ["done", "Got better"], same: ["info", "No real change"], unknown: ["low", "Can't compare yet"] };
const rate = (g) => (g.ok ? html`${share(g.share)}<span class="sub">Likely between ${share(g.low)} and ${share(g.high)}</span>` : html`<span class="muted">Too few to say</span>`);

export async function qualityTab(view) {
  const r = await view.get("/quality");
  const all = r.overall;
  const loss = r.problems.reduce((sum, p) => sum + p.loss, 0);
  view.show(html`
    ${figures([["Checks with a rejection", all.ok ? share(all.share) : "Too few checks", `${all.bad} of ${all.lots} in ${r.days} days`, all.change === "worse"], ["Against the 90 days before", CHANGE[all.change][1], "", all.change === "worse"], ["Lost to defects", rupees(loss), "As entered on the problem reports", loss > 0], ["Customer complaints", r.complaints.length, `${r.complaints.filter((c) => c.status === "open").length} open`]])}
    ${card("What costs you most", table([["Defect", (p) => html`<b>${p.defect}</b><span class="sub">${p.where}</span>`], ["Times", (p) => p.times, "num"], ["Still open", (p) => p.open, "num"], ["Loss", (p) => money(p.loss), "num"]], r.problems, { empty: "No problem reports in the last 90 days." }), { note: r.problems.length > 1 && "Largest loss first." })}
    ${card("Where rejections come from", table([["", (g) => html`<b>${g.name}</b><span class="sub">${g.kind}</span>`], ["Checks", (g) => g.lots, "num"], ["With a rejection", (g) => g.bad, "num"], ["Share", rate, "num"], ["Change", (g) => badge(...CHANGE[g.change])]], r.groups, { empty: "No finished checks in the last 90 days." }),
      { note: "A share is shown from 10 checks on. A change is shown only when it is too large to be chance (19 times out of 20)." })}
    ${r.complaints.length > 0 && card("Complaints", table([["Complaint", (c) => html`<b>${c.subject}</b><span class="sub">${c.number}</span>`], ["Customer", (c) => c.customer], ["Item", (c) => c.item], ["Received", (c) => date(c.received_on)], ["State", (c) => badge(c.status)]], r.complaints))}`);
}
