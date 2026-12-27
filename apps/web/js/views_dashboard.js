import { can, state } from "./api.js";
import { barChart, button, card, columnChart, date, daysUntil, empty, html, icon, meter, money, qty, rupees, rupeesShort, screens, statement, table } from "./ui.js";
import { isCredit, payInvoice, remindLink, taxDue } from "./views_finance.js";

const AGES = [["current", "Not due yet"], ["1_30", "1 to 30 days late"], ["31_60", "31 to 60 days"], ["61_90", "61 to 90 days"], ["90_plus", "Over 90 days"]];
const ages = (buckets) => AGES.map(([key, label]) => ({ label, value: buckets[key] || 0, late: key !== "current" }));

/** Taxable sales for each of the last six months. Credit notes count against the month. */
function monthlySales(invoices) {
  const now = new Date();
  return Array.from({ length: 6 }, (_, i) => {
    const month = new Date(now.getFullYear(), now.getMonth() - 5 + i, 1);
    const key = `${month.getFullYear()}-${String(month.getMonth() + 1).padStart(2, "0")}`;
    const value = invoices
      .filter((inv) => inv.issue_date.startsWith(key) && !["draft", "cancelled"].includes(inv.status) && !["proforma", "opening_balance"].includes(inv.invoice_type))
      .reduce((sum, inv) => sum + Number(inv.subtotal) * (inv.invoice_type === "credit_note" ? -1 : 1), 0);
    return { label: month.toLocaleDateString("en-IN", { month: "short" }), value, tip: `${month.toLocaleDateString("en-IN", { month: "long", year: "numeric" })}: ${rupees(value)}` };
  });
}

/** The few things worth acting on today, most urgent first. */
function todos({ cockpit, invoices, bills, approvals, customers, profile }) {
  const list = [];
  if (!cockpit.kpis.books_balanced) list.push(["danger", "alert", "Your books don't balance", "Total debits and credits differ. Show this to your accountant.", html`<a class="btn sm" href="#/finance/ledger">Open the ledger</a>`]);
  const late = invoices.filter((i) => i.balance_due > 0 && !isCredit(i) && daysUntil(i.due_date) < 0).sort((a, b) => a.due_date.localeCompare(b.due_date));
  for (const inv of late.slice(0, 3)) {
    const remind = remindLink(inv, customers.find((c) => c.id === inv.customer_id), state.bootstrap.company);
    list.push(["danger", "clock", html`${inv.customer_name} owes you <b>${rupees(inv.balance_due)}</b>`, `${inv.invoice_no}, ${-daysUntil(inv.due_date)} days late`,
      html`${remind && html`<a class="btn sm" href="${remind}" target="_blank" rel="noopener">${icon("chat")}Remind</a>`}${can("finance.write") && button("Record payment", "pay", { id: inv.id }, "primary")}`]);
  }
  if (late.length > 3) list.push(["danger", "clock", `${late.length - 3} more late ${late.length === 4 ? "invoice" : "invoices"}`, "", html`<a class="btn sm" href="#/finance/invoices">See all</a>`]);
  const owed = bills.filter((b) => b.balance_due > 0 && !isCredit(b) && daysUntil(b.due_date) <= 7);
  if (owed.length) list.push(["warn", "wallet", html`<b>${rupees(owed.reduce((s, b) => s + b.balance_due, 0))}</b> to pay suppliers this week`, owed.map((b) => b.vendor_name).slice(0, 3).join(", "), html`<a class="btn sm" href="#/finance/bills">See bills</a>`]);
  if (approvals.length) list.push(["info", "check", `${approvals.length} ${approvals.length === 1 ? "request needs" : "requests need"} your approval`, approvals[0].summary, html`<a class="btn sm" href="#/admin/approvals">Review</a>`]);
  const low = cockpit.low_stock_items;
  if (low.length) list.push(["warn", "boxes", low.length === 1 ? html`<b>${low[0].name}</b> is running low` : `${low.length} items are running low`,
    html`${low.slice(0, 3).map((it) => html`<span class="sub">${low.length > 1 && `${it.name}: `}${qty(it.available)} ${it.uom} left, reorder at ${qty(it.reorder_level)}</span>`)}`,
    can("procurement.write") ? html`<a class="btn sm" href="#/procurement/orders?do=reorder">Order more</a>` : html`<a class="btn sm" href="#/inventory/items">See stock</a>`]);
  if (profile?.missing.length) list.push(["info", "print", "Finish your company details", `Your invoices still need your ${profile.missing.join(", ")}`, html`<a class="btn sm" href="#/admin/company?do=details">Add them</a>`]);
  return list;
}

/** The first steps for a company that has not billed anyone yet. */
function firstSteps(profile, items, customers) {
  const steps = [
    ["Enter your company details", "Your GSTIN, address and bank account print on every invoice", !profile.missing.length, "#/admin/company?do=details", "Enter details"],
    ["Bring in your items, customers and suppliers", "From Excel or Tally, with today's stock and what people still owe you", items.length > 0 && customers.length > 0, "#/module/reports/import", "Bring in data"],
    ["Make your first sale", "Take an order and deliver it, or bill at the counter", false, "#/sales/orders?do=create", "New sale"],
  ];
  const next = steps.findIndex(([, , done]) => !done);
  return card("Start here", html`<ul class="todo">${steps.map(([what, detail, done, href, label], i) =>
    html`<li class="${done ? "is-ok" : "is-info"}"><span class="mark">${done ? icon("check") : i + 1}</span><div class="what"><b>${what}</b><span class="sub">${detail}</span></div><div class="actions">${done ? "Done" : html`<a class="btn sm ${i === next && "btn-primary"}" href="${href}">${label}</a>`}</div></li>`)}</ul>`, { note: "Three steps to your first invoice" });
}

async function home(view) {
  const [cockpit, ar, ap, pending, buyers, company] = await Promise.all([
    view.get("/api/v1/bi/cockpit?role=ceo"),
    can("finance.read") ? view.maybe("/api/v1/finance/ar/invoices") : null,
    can("finance.read") ? view.maybe("/api/v1/finance/ap/bills") : null,
    can("approvals.read") && can("core.admin") ? view.maybe("/api/v1/core/approvals/pending") : null,
    can("sales.read") ? view.maybe("/api/v1/sales/customers") : null,
    can("core.admin") ? view.maybe("/api/v1/core/company-profile") : null,
  ]);
  const isNew = company && ar && !ar.invoices.length;
  const stock = isNew ? await view.maybe("/api/v1/inventory/items") : null;
  const k = cockpit.kpis;
  const pl = cockpit.financial_statements.profit_and_loss;
  const invoices = ar?.invoices || [];
  const list = todos({ cockpit, invoices, bills: ap?.bills || [], approvals: pending?.requests || [], customers: buyers?.customers || [], profile: isNew ? null : company?.profile });
  const chips = ["Who owes me money?", "What is low in stock?", "How much GST is due?", "How much profit did I make?", "Anything unusual?"];

  view.show(html`
    ${isNew && firstSteps(company.profile, stock?.items || [], buyers?.customers || [])}
    <section class="standing" aria-label="Where your money stands">
      <a href="#/finance/overview"><div class="kpi-label">Cash and bank</div><div class="figure">${rupees(k.cash_position)}</div></a>
      <span class="op" aria-label="plus">+</span>
      <a href="#/finance/invoices"><div class="kpi-label">Customers owe you</div><div class="figure">${rupees(k.ar_outstanding)}</div><div class="kpi-note ${k.ar_overdue > 0 && "bad"}">${k.ar_overdue > 0 ? `${rupees(k.ar_overdue)} is late` : "Nothing late"}</div></a>
      <span class="op" aria-label="minus">−</span>
      <a href="#/finance/bills"><div class="kpi-label">You owe suppliers</div><div class="figure">${rupees(k.ap_outstanding)}</div></a>
      <span class="op eq" aria-label="equals">=</span>
      <div class="result"><div class="kpi-label">Yours once everyone settles</div><div class="figure">${rupees(k.cash_position + k.ar_outstanding - k.ap_outstanding)}</div></div>
    </section>

    <div class="grid-main">
      ${card("Needs your attention", list.length ? html`<ul class="todo">${list.map(([tone, pic, what, detail, action]) =>
        html`<li class="is-${tone}"><span class="mark">${icon(pic)}</span><div class="what">${what}<span class="sub">${detail}</span></div><div class="actions">${action}</div></li>`)}</ul>`
        : empty("Nothing needs you right now.", "", "check"))}
      ${card("Ask about your business", html`<form class="ask"><label class="w-full" style="margin:0"><span class="sr-only">Your question</span><input name="q" placeholder="Who owes me money?" autocomplete="off"></label><button class="btn btn-primary">Ask</button></form>
        <div class="chips">${chips.map((q) => html`<button type="button" class="chip" data-ask="${q}">${q}</button>`)}</div><div id="answer" aria-live="polite"></div>`)}
    </div>

    <div class="grid-3">
      ${ar && card("Sales by month", columnChart(monthlySales(invoices)), { note: "Before GST" })}
      ${card("Profit so far", html`${statement([
        ["Sales", pl.revenue], ["Cost of goods sold", -pl.cogs], ["Running costs", -pl.operating_expenses], [pl.net_profit < 0 ? "Loss" : "Profit", pl.net_profit, "total"]], rupees)}
        ${pl.revenue > 0 && html`<p class="muted small mt-12">${pl.net_profit >= 0 ? `You keep ₹${Math.round(k.net_margin_pct)} of every ₹100 you sell.` : "You are spending more than you earn."}</p>`}`, { note: "Everything recorded to date" })}
      ${card("How late customers are", barChart(ages(cockpit.ar_aging)), { note: `${rupees(k.ar_outstanding)} to collect` })}
    </div>`);

  view.actions = { pay: ({ id }) => payInvoice(view, invoices.find((i) => i.id === id)) };

  const form = view.root.querySelector(".ask");
  const out = view.root.querySelector("#answer");
  const ask = async (question) => {
    if (!question.trim()) return;
    out.innerHTML = html`<div class="answer muted">Looking…</div>`;
    try {
      const res = await view.post("/api/v1/ai/copilot", { question });
      const books = res.intent === "gst_summary" ? await view.maybe("/api/v1/finance/reports/trial-balance") : null;
      out.innerHTML = html`<div class="answer">${answer(res, books)}</div>`;
    } catch (err) {
      out.innerHTML = html`<div class="answer"><div class="error-box">${err.message}</div></div>`;
    }
  };
  form.onsubmit = (e) => { e.preventDefault(); ask(form.elements.q.value); };
  view.root.querySelectorAll("[data-ask]").forEach((b) => (b.onclick = () => { form.elements.q.value = b.dataset.ask; ask(b.dataset.ask); }));
}

/** Say the answer in words and a small table instead of raw data. */
function answer({ intent, data, summary }, books) {
  switch (intent) {
    case "ar_overdue": {
      const rows = data.top_overdue;
      return html`<p>${rows.length ? `${rows.length === 1 ? "1 payment is" : `${rows.length} payments are`} late, ${rupees(rows.reduce((s, r) => s + r.balance, 0))} in all.` : "Nobody is late. All customer payments are on time."}</p>
        ${rows.length > 0 && table([["Customer", (r) => r.party], ["Days late", (r) => r.days_overdue, "num"], ["Owes", (r) => rupees(r.balance), "num"]], rows)}`;
    }
    case "low_stock":
      return html`<p>${data.items.length ? `${data.items.length} ${data.items.length === 1 ? "item is" : "items are"} at or below the reorder level.` : "Every item is above its reorder level."}</p>
        ${data.items.map((i) => html`<div class="mb-12"><div class="row between"><span>${i.name}</span><span>${qty(i.available)} of ${qty(i.reorder_level)}</span></div>${meter(i.available, i.reorder_level, true)}</div>`)}`;
    case "gst_summary": {
      const due = books ? taxDue(books).gst : data.gstr3b_net_payable;
      const paid = data.gstr3b_net_payable - due;
      return html`<p>${due > 0 ? `GST to pay is ${rupees(due)}.` : `No GST to pay. You have ${rupees(-due)} of credit to carry forward.`}</p>
        ${statement([["GST on sales", data.gstr1_outward_supplies.total_output_tax], ["Less GST on purchases", -data.gstr2b_itc.eligible_itc], Math.abs(paid) > 0.004 && ["Less paid already", -paid], [due > 0 ? "To pay" : "Credit", Math.abs(due), "total"]], rupees)}`;
    }
    case "financial_statements": {
      const pl = data.profit_and_loss;
      return html`<p>${pl.net_profit >= 0 ? `You made a profit of ${rupees(pl.net_profit)}` : `You made a loss of ${rupees(-pl.net_profit)}`} on sales of ${rupees(pl.revenue)}.</p>`;
    }
    case "anomalies":
      return html`<p>${data.anomalies.length ? `${data.anomalies.length} ${data.anomalies.length === 1 ? "thing" : "things"} worth a look.` : "Nothing unusual found."}</p>${data.anomalies.map((a) => html`<p class="small mb-12">${a.message}</p>`)}`;
    case "cash_flow_forecast":
      return html`<p>You have ${rupees(data.current_cash)} in cash and bank.</p><p class="muted small">A forecast needs a few months of real entries, so it is not shown yet.</p>`;
    case "summary":
      return html`<p>Here is the overall picture.</p>${statement([["Sales", data.revenue], ["Profit", data.net_profit], ["Cash and bank", data.cash_position], ["To collect", data.ar_outstanding], ["To pay", data.ap_outstanding], ["Stock", data.inventory_value]], rupees)}
        <p class="muted small mt-12">I can answer about late payments, stock, GST, profit and unusual entries.</p>`;
    default:
      return html`<p>${summary}</p>`;
  }
}

export const renderDashboard = screens({ screen: home });
