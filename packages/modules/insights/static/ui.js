import { badge, bindPeriod, button, card, columnChart, date, empty, figures, html, list, money, period, periodBar, qty, query, rupees, rupeesShort, screens, signed, statement, table } from "./kit.js";

const BASE = "/api/v1/insights";
const monthName = (key) => new Date(`${key}-01T00:00:00`).toLocaleDateString("en-IN", { month: "short" });
const over = (v) => html`<span class="${v > 0 && "late"}">${money(v)}</span>`;
const percent = (v) => (v === null ? "–" : `${v}%`);

// ── The company ─────────────────────────────────────────────────────────
const effect = (a) => html`<b class="num">${rupees(a.monthly)}</b><span class="sub">a month</span>`;
const actionTable = (rows, none) => table([
  ["What to do", (a) => html`<b>${a.title}</b><span class="sub">${a.how}</span>${a.names.length > 0 && html`<span class="sub">${a.names.slice(0, 5).join(", ")}${a.names.length > 5 && ` and ${a.names.length - 5} more`}</span>`}`],
  ["How it is worked out", (a) => html`${a.sum}<span class="sub">${a.exact ? "From your books, if:" : "Estimate, if:"} ${a.assumes}</span>`],
  ["Worth up to", effect, "num"],
], rows, none);

function planText(plan, actions) {
  const names = plan.actions.map((key) => actions.find((a) => a.key === key).title.toLowerCase());
  const gap = `You need ${rupees(plan.gap)} more a month to stop losing money.`;
  if (!names.length) return `${gap} ${plan.extra_sales === null ? "More sales won't help until prices or direct costs change." : `At today's margin that takes ${rupees(plan.extra_sales)} more sales a month, or lower running costs.`}`;
  const steps = `${gap} These cover ${rupees(Math.min(plan.covered, plan.gap))} of it: ${names.join("; ")}.`;
  if (plan.left <= 0) return `${steps} That is enough.`;
  return `${steps} ${rupees(plan.left)} is still missing${plan.extra_sales === null ? "." : `, which takes ${rupees(plan.extra_sales)} more sales a month at today's margin, or lower running costs.`}`;
}

const whatIf = html`<form class="fields" data-what-if>
  ${[["price", "Selling prices"], ["volume", "Quantity sold"], ["cost", "Direct costs"], ["running", "Running costs"]].map(([name, label]) => html`<label>${label}, change in %<input type="number" step="any" name="${name}" value="0"></label>`)}
  </form><div data-what-if-result role="status"></div>`;

function bindWhatIf(view) {
  const form = view.root.querySelector("[data-what-if]");
  const result = view.root.querySelector("[data-what-if-result]");
  let latest = 0;
  const run = async () => {
    const mine = ++latest;
    const r = await view.maybe(`/what-if${query(Object.fromEntries(new FormData(form)))}`);
    if (mine !== latest) return;
    result.innerHTML = r ? html`${figures([["Profit a month now", rupees(r.now)], ["It would be", rupees(r.profit), r.profit < 0 ? "A loss" : "", r.profit < 0], ["Difference", rupees(r.change)]])}` : html`<p class="muted">Enter changes between -100 and 1000.</p>`;
  };
  form.onsubmit = (e) => e.preventDefault();
  form.oninput = run;
  run();
}

function aiCard(r) {
  if (r.ai) return card("Ask about these figures", html`<p class="muted">Everything on this screen is worked out from your books and needs no AI. AI can also explain it in words and answer questions. ${r.ai}</p>`);
  return card("Ask about these figures", html`<form class="fields" data-ask><label class="wide">Your question<input name="question" maxlength="500" placeholder="Leave empty for an explanation of the whole result"></label></form>
    <div class="actions">${button("Ask AI", "ask")}</div><div data-answer role="status"></div>`, { note: "AI reads the figures on this screen, with product and customer names, and explains them. It does not calculate." });
}

const said = ({ text, unknown }) => html`${text}${unknown.length > 0 && html` <span class="late small">Not found in your figures: ${unknown.join(", ")}</span>`}`;

async function ask(view) {
  const box = view.root.querySelector("[data-answer]");
  const { question } = Object.fromEntries(new FormData(view.root.querySelector("[data-ask]")));
  box.innerHTML = html`<p class="muted">Reading your figures. This can take a minute.</p>`;
  let found;
  try {
    const { id } = await view.post("/ask", { ...period(), question });
    for (let wait = 1500; box.isConnected; wait = Math.min(wait * 1.3, 8000)) {
      await new Promise((done) => setTimeout(done, wait));
      found = await view.get(`/answers/${id}`);
      if (found.status !== "running") break;
    }
  } catch (error) {
    box.innerHTML = "";
    throw error;
  }
  if (!box.isConnected) return;
  const { result, status, error } = found;
  box.innerHTML = status === "failed" ? html`<p class="late">${error}</p>` : html`<p>${said(result.answer)}</p>
    ${result.points.length > 0 && html`<h4>Why</h4>${list(result.points.map(said))}`}${result.first_steps.length > 0 && html`<h4>What to do first</h4>${list(result.first_steps.map(said))}`}
    <p class="muted small">Written by AI from the figures on this screen. Check before you act on it.</p>`;
}

async function companyTab(view) {
  const r = await view.get(`/review${query()}`);
  const lost = r.net < 0;
  const even = r.break_even;
  const label = lost ? "Loss" : "Profit";
  view.show(html`${periodBar()}
    ${card(r.headline, html`<p>${r.reason}</p>${r.cautions.length > 0 && html`<h4>Before you rely on this</h4>${list(r.cautions.map((c) => c.text))}`}`, { note: r.words })}
    ${figures([
      ["Sales", rupees(r.sales), "Before GST"],
      ["Left after direct costs", rupees(r.earned), "Goods, projects, service and transport"],
      [label, rupees(Math.abs(r.net)), r.likely_net !== null ? `Probably nearer ${rupees(r.likely_net)} once all costs are in` : r.compared && `${rupees(r.compared.net)} in ${r.compared.words}`, lost || r.likely_net < 0],
      ["Sales you need to break even", even.needed_month === null ? "–" : `${rupeesShort(even.needed_month)} a month`, even.needed_month === null ? "No sales would be enough at today's margin" : `You sell ${rupeesShort(even.sales_month)} a month`, even.needed_month === null || even.needed_month > even.sales_month],
    ])}
    ${r.plan && card("How to stop the loss", html`<p>${planText(r.plan, r.actions)}</p>`)}
    ${card(lost ? "What would save money" : "What would add to your profit", actionTable([...r.actions, ...r.growth].sort((a, b) => b.monthly - a.monthly), "Nothing stands out in this period: no product was sold below cost, and no cost grew faster than sales."), { note: "The largest first. Each product is counted in one saving only." })}
    ${card("What changed your profit", r.compared ? html`${table([
      ["Reason", (b) => html`${b.label}${b.top.length > 0 && html`<span class="sub">${b.top.map((t) => `${t.name} ${rupees(t.amount)}`).join(", ")}</span>`}`],
      ["Effect on profit", (b) => signed(b.amount, money), "num"],
    ], r.bridge, "Nothing changed.")}${statement([[`Result in ${r.compared.words}`, r.compared.net], ["All the changes above", r.net - r.compared.net], [`Result in ${r.words}`, r.net, "total"]])}` : html`<p class="muted">${r.no_comparison}</p>`)}
    <div class="grid-2">
      ${card("Where the result comes from", statement([...r.parts.map((p) => [p.name, p.earned]), ["Left after direct costs", r.earned, "total"], ...r.costs.map((c) => [c.name, -c.amount]), [label, r.net, "total"]]), { note: "Straight from the ledger" })}
      ${card("Sales by month", r.trend.length ? html`${columnChart(r.trend.map((t) => ({ label: monthName(t.month), value: t.sales })), rupeesShort)}${table([["Month", (t) => monthName(t.month)], ["Sales", (t) => rupees(t.sales), "num"], ["Result", (t) => signed(t.profit, rupees), "num"]], r.trend)}` : empty("Nothing entered yet."))}
    </div>
    ${r.risks.length > 0 && card("What could hurt", list(r.risks))}
    ${card("Try a change", whatIf, { note: "Your monthly result if these moved, with everything else as in this period" })}
    ${aiCard(r)}`);
  view.actions = { ask: () => ask(view) };
  bindPeriod(view);
  bindWhatIf(view);
}

// ── Areas ───────────────────────────────────────────────────────────────
const AREAS = {
  products: (a) => card("Each product", table([
    ["Product", (i) => html`${i.name}<span class="sub">${i.sku}</span>`], ["Sold", (i) => qty(i.qty), "num"], ["Sales", (i) => money(i.sales), "num"], ["Profit", (i) => signed(i.profit, money), "num"], ["Margin", (i) => percent(i.margin), "num"],
    ["Change in profit", (i) => (i.change === null ? "–" : signed(i.change, money)), "num"],
    ["From quantity", (i) => (i.why ? money(i.why.volume ?? i.why.added ?? i.why.stopped) : "–"), "num"], ["From price", (i) => (i.why ? money(i.why.price) : "–"), "num"], ["From cost", (i) => (i.why ? money(i.why.cost) : "–"), "num"],
  ], a.rows, { search: "Find a product", export: "Product profit", empty: "No products were sold." }), { note: "Before running costs. The last three columns add up to the change." }),
  customers: (a) => card("Each customer", table([
    ["Customer", (c) => c.name], ["Sales", (c) => money(c.sales), "num"], ["Profit", (c) => signed(c.profit, money), "num"], ["Margin", (c) => percent(c.margin), "num"], ["Change in profit", (c) => (c.change === null ? "–" : signed(c.change, money)), "num"],
    ["Owes you today", (c) => money(c.owed), "num"], ["Overdue", (c) => (c.overdue > 0 ? html`<span class="late">${money(c.overdue)}</span>` : "–"), "num"],
  ], a.rows, { search: "Find a customer", export: "Customer profit", empty: "No customer bought products." }), { note: "Profit on products, before running costs" }),
  cash: (a) => card("From profit to cash", statement([...a.steps.map((s) => [s.label, s.amount]), ["Change in cash and bank", a.change, "total"], ["Cash and bank at the start", a.opening], ["Cash and bank at the end", a.closing, "total"]]), { note: "Why the money in hand did not move by the same amount as the profit" }),
  stock: (a) => card("Each item in stock", table([
    ["Item", (i) => html`${i.name}<span class="sub">${i.sku}</span>`], ["In stock", (i) => `${qty(i.qty)} ${i.uom}`, "num"], ["Value", (i) => money(i.value), "num"],
    ["Lasts", (i) => (i.days === null ? (i.new ? "New item" : badge("overdue", "Not used in 90 days")) : `${i.days} days`)], ["More than 90 days need", (i) => (i.idle > 0 ? html`<span class="late">${money(i.idle)}</span>` : "–"), "num"],
  ], a.rows, { search: "Find an item", export: "Stock review", empty: "No stock." }), { note: "Today, whatever period you chose" }),
  buying: (a) => card("What you bought", table([
    ["Item", (i) => html`${i.name}<span class="sub">${i.sku}</span>`], ["Received", (i) => qty(i.qty), "num"], ["Spent", (i) => money(i.spent), "num"], ["Rate before", (i) => (i.rate_before === null ? "–" : money(i.rate_before)), "num"], ["Rate now", (i) => money(i.rate), "num"],
    ["Change", (i) => (i.rise === null ? "–" : html`<span class="${i.rise > 0 && "late"}">${i.rise > 0 ? "+" : ""}${i.rise}%</span>`), "num"], ["Cost you", (i) => (i.effect === null ? "–" : money(i.effect)), "num"],
  ], a.rows, { search: "Find an item", export: "Buying rates", empty: "Nothing was received." }), { note: "Average rate before GST. In the last column, a minus is a saving." }),
  orders: (a) => card("Orders to deliver", table([
    ["Order", (o) => html`${o.no}<span class="sub">${o.customer}</span>`], ["Promised", (o) => (o.promised ? html`${date(o.promised)}<span class="sub">${o.late_days > 0 ? html`<span class="late">${o.late_days} days late</span>` : ""}</span>` : "–")],
    ["Still to deliver", (o) => money(o.value), "num"], ["Cost today", (o) => money(o.cost), "num"], ["Will earn", (o) => (o.profit === null ? "Cost not known" : signed(o.profit, money)), "num"], ["Margin", (o) => percent(o.margin), "num"],
  ], a.rows, { search: "Find an order", export: "Orders to deliver", empty: "Every order is delivered." }), { note: "Before GST and running costs. Cost is the average cost of your stock today, or the item's standard cost." }),
  production: (a) => table([
    ["Product", (i) => html`${i.name}<span class="sub">${i.sku}</span>`], ["Work orders", (i) => i.orders, "num"], ["Made", (i) => qty(i.made), "num"], ["Rejected", (i) => `${i.rejected_pct}%`, "num"], ["Planned cost", (i) => money(i.planned), "num"], ["Real cost", (i) => money(i.actual), "num"], ["Over plan", (i) => over(i.extra), "num"],
    ["Material", (i) => over(i.over.material), "num"], ["Wages", (i) => over(i.over.labour), "num"], ["Machine", (i) => over(i.over.machine), "num"],
  ], a.rows, { export: "Production cost" }),
  projects: (a) => table([
    ["Project", (p) => html`${p.name}<span class="sub">${p.no}</span>`], ["Status", (p) => badge(p.status)], ["Income expected", (p) => money(p.income), "num"], ["Spent so far", (p) => money(p.cost), "num"], ["Should earn", (p) => (p.internal ? "Own project" : signed(p.expected, money)), "num"], ["To invoice now", (p) => money(p.ready), "num"], ["Watch", (p) => p.alerts.join(". ") || "–"],
  ], a.rows, { export: "Project results" }),
  transport: (a) => table([
    ["Vehicle", (v) => html`${v.reg_no}<span class="sub">${v.model}</span>`], ["Trips", (v) => v.trips, "num"], ["Distance", (v) => `${qty(v.km)} km`, "num"], ["Cost", (v) => money(v.total), "num"], ["Freight", (v) => money(v.freight), "num"], ["Left over", (v) => signed(v.left_over, money), "num"], ["Cost per km", (v) => (v.cost_per_km === null ? "–" : money(v.cost_per_km)), "num"], ["Km a litre", (v) => v.mileage ?? "–", "num"],
  ], a.rows, { export: "Vehicle results" }),
};
const WORK = [["production", "Production"], ["projects", "Projects, as they stand today"], ["transport", "Transport"]];

const areaTab = (name) => async (view) => {
  const r = await view.get(`/review${query()}`);
  const a = r.areas[name];
  view.show(html`${periodBar()}${card(a.headline, a.points.length ? list(a.points) : html`<p class="muted">Nothing stands out.</p>`, { note: name === "orders" || name === "stock" ? "As it stands today" : r.compared ? `${r.words}, compared with ${r.compared.words}` : r.words })}${AREAS[name](a)}`);
  bindPeriod(view);
};

async function workTab(view) {
  const r = await view.get(`/review${query()}`);
  const shown = WORK.filter(([name]) => r.areas[name]);
  view.show(html`${periodBar()}${shown.map(([name, title]) => {
    const a = r.areas[name];
    return card(title, html`<p><b>${a.headline}</b></p>${a.points.length > 0 && list(a.points)}${AREAS[name](a)}`);
  })}${!shown.length && card("Production, projects and transport", html`<p class="muted">Nothing was finished, spent or billed here in this period.</p>`)}`);
  bindPeriod(view);
}

export const render = screens({ base: BASE, tabs: [["company", "Whole company", companyTab], ["products", "Products", areaTab("products")], ["customers", "Customers", areaTab("customers")], ["cash", "Cash", areaTab("cash")], ["stock", "Stock", areaTab("stock")], ["buying", "Buying", areaTab("buying")], ["orders", "Orders", areaTab("orders")], ["work", "Production and jobs", workTab]] });
