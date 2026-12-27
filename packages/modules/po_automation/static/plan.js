import { can } from "/js/api.js";
import { badge, button, card, date, dueNote, empty, facts, html, icon, qty, rupees, table } from "/js/ui.js";
import { list } from "./shared.js";

const DAY = 86400000;
const at = (iso) => new Date(`${iso}T00:00:00`).getTime();
const short = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
const span = (a, b) => (a === b ? short(a) : `${short(a)} to ${short(b)}`);

export function planCards(o, open, aiOff) {
  const { plan } = o;
  if (!plan.possible) return o.status === "review" && card("The plan", empty(plan.reason || "The plan is made once the order is clear.", "", "clock"));
  const chosen = plan.options.find((x) => x.id === plan.choice);
  return html`
    ${card(o.status === "done" ? "The plan it was set up with" : "The plan", html`
      ${plan.words.map((w) => html`<p class="mb-12">${w}</p>`)}
      ${facts([["Ready to go", date(chosen.last)], ["Wanted by", plan.needed_by && html`${date(plan.needed_by)} ${badge(chosen.on_time ? "approved" : "overdue", chosen.on_time ? "In time" : "Late")}`], ["Worth before GST", rupees(plan.value)], ["Costs you about", plan.cost > 0 && rupees(plan.cost)], ["Leaves you", plan.cost > 0 && rupees(plan.value - plan.cost)]])}
      ${plan.options.length > 1 && list(plan.options.map((x) => html`<li class="${x.id === plan.choice ? "is-ok" : "is-info"}"><span class="mark">${icon(x.id === plan.choice ? "check" : "truck")}</span><div class="what"><b>${x.label}</b><span class="sub">${x.parts.map((p) => `${p.what} on ${date(p.day)}`).join(", ")}</span></div>
        <div class="actions">${x.id === plan.choice ? "Chosen" : open && button("Choose this", "option", { id: x.id })}</div></li>`))}
      ${adviceBox(o, open, aiOff)}`,
    { note: "Worked out from your stock, recipes, free machine time, work already on the floor and goods on the way. No AI is used for the figures." })}
    ${(plan.make.length > 0 || plan.buy.length > 0 || plan.outside.length > 0) && card("When each thing happens", calendar(plan))}
    ${plan.make.length > 0 && card("What to make", table([
      ["Step", (s) => html`${s.name}${s.checked && html`<span class="sub">Quality check before it moves on</span>`}`], ["For", (s) => html`${qty(s.job.qty)} ${s.job.uom} of ${s.job.name}${s.job.extra > 0 && html`<span class="sub">${qty(s.job.extra)} extra because of the lot size</span>`}`],
      ["Where", (s) => s.centre], ["When", (s) => span(s.start, s.end)], ["How the time was worked out", (s) => html`<span class="small muted">${s.how}</span>`],
    ], plan.make.flatMap((job) => (job.steps.length ? job.steps : [{ name: "Make it", centre: "", start: job.start, end: job.finish, how: job.how }]).map((s) => ({ ...s, job })))))}
    ${(plan.buy.length > 0 || plan.outside.length > 0) && card("What to buy", table([
      ["Item", (b) => html`${b.name}<span class="sub">${b.sku}</span>`], ["Quantity", (b) => `${qty(b.qty)} ${b.uom}`, "num"],
      ["From", (b) => b.vendor || html`<span class="late">No supplier yet</span><span class="sub">You choose one after it is set up</span>`],
      ["About", (b) => (b.unit_cost ? rupees(b.unit_cost * b.qty) : ""), "num"], ["Here by", (b) => html`${date(b.arrives || b.finish)}<span class="sub">${b.how}</span>`],
    ], [...plan.buy, ...plan.outside]))}
    ${plan.stock.length > 0 && card("What is needed, and what you have", table([
      ["Item", (s) => html`${s.name}<span class="sub">${s.sku}</span>`], ["Needed", (s) => qty(s.need), "num"], ["From the store", (s) => qty(s.from_stock), "num"], ["On the way", (s) => (s.coming ? qty(s.coming) : ""), "num"],
      ["Short", (s) => (s.short ? html`<span class="late">${qty(s.short)}</span>` : ""), "num"], ["How it was worked out", (s) => html`<span class="small muted">${s.how}</span>`],
    ], plan.stock, { export: "Materials needed" }))}`;
}

/** One bar for each thing to make or buy, on one line of days. */
function calendar(plan) {
  const rows = [
    ...plan.buy.map((b) => ({ label: b.name, what: "Buy", from: plan.today, to: b.arrives, bought: true })),
    ...plan.outside.map((b) => ({ label: b.name, what: "Job work", from: b.start, to: b.finish, bought: true })),
    ...plan.make.map((m) => ({ label: m.name, what: "Make", from: m.start, to: m.finish })),
  ];
  const send = plan.options.find((x) => x.id === plan.choice).last;
  rows.push({ label: "Goes to the customer", what: "Send", from: send, to: send });
  const first = at(plan.today);
  const days = Math.max(1, Math.round((Math.max(at(send), ...rows.map((r) => at(r.to))) - first) / DAY) + 1);
  const pct = (n) => `${((n / days) * 100).toFixed(2)}%`;
  return html`<div class="bars">${rows.map((r) => {
    const start = Math.round((at(r.from) - first) / DAY);
    const length = Math.max(1, Math.round((at(r.to) - at(r.from)) / DAY) + 1);
    return html`<div class="bar-row ${r.bought && "is-late"}" data-tip="${r.what} ${r.label}: ${span(r.from, r.to)}"><span>${r.label}</span><div class="bar-track"><div class="bar-fill" style="margin-left:${pct(start)};width:${pct(length)};border-radius:4px"></div></div><span class="num">${span(r.from, r.to)}</span></div>`;
  })}</div><p class="muted small mt-12">From ${date(plan.today)} to ${date(new Date(first + (days - 1) * DAY).toLocaleDateString("en-CA"))}.${rows.some((r) => r.bought) && " The second colour is for goods that come from outside."}</p>`;
}

function adviceBox(o, open, aiOff) {
  if (!open) return "";
  const a = o.advice;
  if (a.state === "working") return html`<div class="answer muted">AI is weighing the plan…</div>`;
  if (a.state === "ready") {
    const best = o.plan.options.find((x) => x.id === a.best_option);
    return html`<div class="answer"><p>AI's view: ${best.label.charAt(0).toLowerCase() + best.label.slice(1)}</p>${a.why}${a.watch_out && html`<p class="mt-8"><b>Watch:</b> ${a.watch_out}</p>`}${a.next_step && html`<p class="mt-8"><b>Today:</b> ${a.next_step}</p>`}<p class="muted small mt-8">Written by AI from the plan above. The figures are the plan's own. You decide.</p></div>`;
  }
  return html`<div class="answer">${a.state === "failed" && html`<p>${a.problem}</p>`}${aiOff ? html`<span class="muted small">AI can weigh the options in words once it is connected. ${aiOff} The plan does not need it.</span>` : button(a.state === "failed" ? "Ask AI again" : "Ask AI to weigh it", "advice")}</div>`;
}

// ── After it was set up ─────────────────────────────────────────────────
const KINDS = { sales_order: "Sales order", work_order: "Work order", subcontract_order: "Job work", purchase_order: "Purchase order", requisition: "Purchase request" };
const PLACES = { sales_order: ["sales.read", "#/sales/orders?q="], work_order: ["manufacturing.read", "#/module/manufacturing/orders?q="], subcontract_order: ["manufacturing.read", "#/module/manufacturing/jobwork?q="], purchase_order: ["procurement.read", "#/procurement/orders?q="] };

function numberLink(x) {
  const [permission, address] = PLACES[x.kind] || [];
  return permission && can(permission) ? html`<a href="${address}${encodeURIComponent(x.number)}">${x.number}</a>` : x.number;
}

export function trackCard(o) {
  const t = o.track;
  return card("Where it stands", html`
    ${t.late.length > 0 && html`<div class="error-box">${t.late.join(". ")}</div>`}
    ${facts([["Now", t.stage], ["Goes to the customer", t.due && html`${date(t.due)}, ${dueNote(t.due)}`], ["Made", t.made[1] > 0 && `${t.made[0]} of ${t.made[1]} work orders`], ["Bought", t.bought[1] > 0 && `${t.bought[0]} of ${t.bought[1]} purchase orders are in`]])}
    ${table([
      ["Number", numberLink], ["What", (x) => html`${x.label}<span class="sub">${KINDS[x.kind]}</span>`], ["Due", (x) => date(x.due)], ["Progress", (x) => html`${badge(x.status)}${x.progress && html`<span class="sub">${x.progress}</span>`}`],
      ["", (x) => (x.items?.length > 0 && can("procurement.write") ? button("Choose a supplier", "order", { id: x.id }) : x.status === "pending_approval" && can("approvals.write") && can("core.admin") && html`<a class="btn sm" href="#/admin/approvals">Approve</a>`), "do"],
    ], t.links)}`, { note: o.automatic ? "Set up by itself, within your limits" : "" });
}
