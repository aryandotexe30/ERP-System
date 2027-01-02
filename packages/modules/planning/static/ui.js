import { api, can } from "/js/api.js";
import { badge, button, card, columnChart, confirmAction, date, empty, facts, figures, html, openForm, qty, screens, table } from "/js/ui.js";
import { productionTab } from "./production.js";
import { recordTab, risksTab, whatIfTab } from "./risks.js";
import { simulationTab } from "./simulation.js";

const BASE = "/api/v1/planning";
const month = (key) => new Date(`${key}-01T00:00:00`).toLocaleDateString("en-IN", { month: "short", year: "2-digit" });
const whole = (v) => qty(Math.round(v));
const amount = (v) => (v >= 20 ? whole(v) : qty(Math.round(v * 100) / 100));
const pieces = (r, v) => (["ROLL", "PCS", "NOS", "BOX"].includes(r.uom) ? qty(Math.ceil(v - 1e-9)) : amount(v));
const days = (v) => `${qty(Math.round(v * 10) / 10)} ${v === 1 ? "day" : "days"}`;
const may = () => can("manufacturing.write");
const name = (r) => html`${button(r.name, "open", { id: r.id })}<span class="sub">${r.sku}</span>`;

const STATES = { out: ["critical", "Nothing in store"], short: ["low", "Get more now"], enough: ["ok", "Enough"], order: ["info", "Made to order"], none: ["draft", "No sales expected"] };
const state = (r) => badge(STATES[r.state][0], r.state === "order" && r.how === "buy" ? "Bought to order" : STATES[r.state][1]);
const TRUST = { good: ["ok", "Reliable"], fair: ["low", "Fair"], rough: ["draft", "Rough guess"] };
const trust = (level) => badge(...TRUST[level]);
const HABITS = { regular: "Every month", seasonal: "In a season", occasional: "Now and then", new: "New customer", stopped: "Stopped buying" };
const way = (d) => (d.way === "growing" || d.way === "shrinking" ? html`<span class="${d.way === "shrinking" && "late"}">${d.way === "growing" ? "Growing" : "Falling"} by ${whole(Math.abs(d.per_month))} a month</span>` : d.way === "steady" ? "Steady" : "Too early to say");
const trend = (r) => (r.customers.some((c) => c.kind === "seasonal") ? "Seasonal" : way(r.direction));
const longer = (o) => (o.months === null ? "No one else buys this" : `${qty(Math.round(o.months * 10) / 10)} months for everyone else to use up`);

// ── Products ────────────────────────────────────────────────────────────
const useLevels = (view, items) => confirmAction(items ? "Use these levels for this item?" : "Use these levels for every item?",
  "This replaces the minimum stock and reorder level on the items, and the planner's own weekly forecast in the material plan. Forecast weeks you typed yourself are kept. Nothing is ordered or made.",
  "Use these levels", async () => {
    const done = await view.post("/apply", items ? { items } : {});
    view.toast(`Saved: ${done.stock} kept in stock, ${done.order} made or bought to order`);
    view.reload();
  });

async function productsTab(view) {
  const plan = await view.get("/plan");
  const { products, materials } = plan;
  const kept = products.filter((r) => r.stocked);
  const low = [...products, ...materials].filter((r) => ["short", "out"].includes(r.state));
  const big = products.flatMap((r) => r.large.filter((o) => o.left > 0 && o.months !== null).map((o) => ({ ...o, product: r.name, id: r.id, uom: r.uom })));
  view.show(html`
    ${figures([["Keep in stock", kept.length, `of ${products.length} products`], ["Make to order", products.length - kept.length], ["Get more now", low.length, "Products and materials", low.length > 0], ["Large single orders open", big.length, "Left out of the forecast", big.length > 0]])}
    ${big.length > 0 && card("Large orders to confirm first", table([
      ["Order", (o) => html`${o.number}<span class="sub">${o.customer}</span>`], ["Product", (o) => button(o.product, "open", { id: o.id })], ["Quantity", (o) => `${qty(o.left)} ${o.uom}`, "num"],
      ["If it is cancelled", longer], ["Can it be cancelled?", (o) => (o.firm ? badge("ok", "No, it is firm") : badge("low", "Yes"))],
    ], big, ""), { note: "Agree on an advance or a non-cancellable order before you buy material" })}
    ${card("Products", products.length ? table([
      ["Product", name], ["Suggestion", (r) => html`${r.stocked ? "Keep in stock" : "Make to order"}<span class="sub">${r.why.split(". ")[0]}</span>`],
      ["Expected a month", (r) => (r.stocked ? html`${amount(r.sales_next[0])}<span class="sub">${trend(r)}</span>` : "–"), "num"],
      ["In store", (r) => html`${amount(r.in_store)}${r.waiting > 0 && html`<span class="sub">${amount(r.waiting)} ordered</span>`}`, "num"],
      ["Minimum", (r) => (r.stocked ? pieces(r, r.minimum) : "–"), "num"], ["Make more at", (r) => (r.stocked ? pieces(r, r.order_at) : "–"), "num"], ["Now", state],
    ], products, { search: "Find a product", export: "Stock plan" }) : empty("Enter sales orders and the planner shows what to keep in stock."), {
      actions: may() && products.length > 0 && html`${button("Rules", "rules")}${button("Use these levels", "use", {}, "primary")}`, note: "Worked out from your own orders. Nothing changes until you use the levels.",
    })}`);
  view.actions = {
    open: ({ id }) => view.go(itemScreen, id),
    use: () => useLevels(view),
    rules: () => openForm({
      title: "Rules", values: plan.settings,
      fields: [
        { name: "months_needed", label: "Keep in stock when it sold in this many of the last 12 months", type: "number", required: true, wide: true },
        { name: "new_customer_pct", label: "Extra for new customers, % of a month's sales", type: "number", required: true, wide: true },
      ],
      onSubmit: (data) => view.post("/settings", data).then(view.reload),
    }),
  };
}

// ── Materials ───────────────────────────────────────────────────────────
const wait = (r) => html`${days(r.lead.days)}${r.supply.deliveries ? html`<span class="sub">Comes every ${days(r.supply.deliveries.every)} on ${r.supply.deliveries.po_no}</span>`
  : r.how === "buy" && html`<span class="sub">${r.supply.receipts >= 3 ? `From ${r.supply.receipts} receipts. The item says ${days(r.supply.typed)}` : "As entered on the item"}</span>`}`;

async function materialsTab(view) {
  const { materials } = await view.get("/plan");
  view.show(card("Materials and semi-finished goods", table([
    ["Item", name], ["Time to get it", wait], ["Used a month", (r) => (r.stocked ? `${amount(r.per_month)} ${r.uom}` : "–"), "num"], ["In store", (r) => amount(r.in_store), "num"], ["On the way", (r) => (r.on_way ? amount(r.on_way) : "–"), "num"],
    ["Open orders need", (r) => (r.waiting + r.for_orders > 0 ? html`${amount(r.waiting + r.for_orders)}${r.free < 0 && html`<span class="sub late">${amount(-r.free)} short</span>`}` : "–"), "num"],
    ["Get more at", (r) => (r.stocked ? html`${pieces(r, r.order_at)}<span class="sub">Minimum ${pieces(r, r.minimum)}</span>` : "–"), "num"], ["Now", state],
  ], materials, { search: "Find a material", export: "Material plan", empty: "Add bills of materials and the planner shows what each product needs." }), { note: "From the bills of materials. All open orders count, however far away or large, after the goods you already have" }));
  view.actions = { open: ({ id }) => view.go(itemScreen, id) };
}

// ── Customers ───────────────────────────────────────────────────────────
const saysMore = (c) => (c.said_rate.ok ? `Buys ${Math.round(c.said_rate.share * 100)}% of what they say` : c.said.length ? "Not enough months to compare yet" : "");

async function customersTab(view) {
  const { products, coming } = await view.get("/plan");
  const rows = products.flatMap((r) => r.customers.map((c) => ({ ...c, product: r })));
  const known = [...new Map(rows.filter((c) => c.id).map((c) => [c.id, c.name]))].sort((a, b) => a[1].localeCompare(b[1]));
  view.show(card("Who buys what, and how regularly", table([
    ["Customer", (c) => c.name || "Counter sales"], ["Product", (c) => button(c.product.name, "open", { id: c.product.id })],
    ["Buys", (c) => html`${HABITS[c.kind]}<span class="sub">${c.of ? `${c.bought_in} of the last ${c.of} months` : "First order this month"}</span>`], ["Average a month", (c) => amount(c.average), "num"], ["Direction", (c) => (c.kind === "stopped" ? html`<span class="late">Last order ${date(c.last)}</span>` : c.kind === "seasonal" ? "Seasonal" : way(c.direction))],
    ["Expected next month", (c) => (c.next ? html`${amount(c.next[1])}<span class="sub">${saysMore(c)}</span>` : "–"), "num"],
  ], rows, { search: "Find a customer or product", export: "Customer forecast", empty: "No orders yet." }), {
    note: "Only regular and seasonal customers get their own forecast", actions: may() && known.length > 0 && button("Enter a customer's forecast", "say", {}, "primary"),
  }));
  view.actions = {
    open: ({ id }) => view.go(itemScreen, id),
    say: () => openForm({
      title: "What a customer says they will buy", note: "The planner compares it with what they really order. After three months it corrects their figures by the difference.", values: { month: coming[1], months: 3 },
      fields: [
        { name: "customer_id", label: "Customer", type: "select", required: true, options: known }, { name: "item_id", label: "Product", type: "select", required: true, options: products.map((r) => [r.id, r.name]) },
        { name: "month", label: "First month", type: "month", required: true }, { name: "months", label: "Number of months", type: "number", required: true }, { name: "qty", label: "Quantity a month", type: "number", help: "Leave empty to remove what was entered" },
      ],
      onSubmit: (data) => view.post("/customer-forecasts", data).then(view.reload),
    }),
  };
}

// ── One item ────────────────────────────────────────────────────────────
function working(r) {
  const unit = r.uom;
  return facts([
    ["Used while waiting", `${amount(r.during)} ${unit}, at ${amount(r.per_month)} a month for ${days(r.lead.days)}`],
    ["For a wrong forecast or a late delivery", `${amount(r.safety)} ${unit}, enough 95 times in 100`],
    r.for_new > 0 && ["For new customers", `${amount(r.for_new)} ${unit}`],
    ["Minimum stock", `${pieces(r, r.minimum)} ${unit}. The item now has ${amount(r.now_minimum)}`],
    [r.how === "buy" ? "Buy more at" : "Make more at", `${pieces(r, r.order_at)} ${unit}. The item now has ${amount(r.now_reorder)}`],
  ].filter(Boolean));
}

async function itemScreen(view, id) {
  const plan = await view.get("/plan");
  const product = plan.products.find((r) => r.id === id);
  const r = product || plan.materials.find((m) => m.id === id);
  if (!r) return view.show(card("Not in the plan", empty("This item has no orders in the plan any more.")));
  const large = product ? r.large.filter((o) => o.months !== null) : [];
  const free = r.free < 0 ? `${amount(-r.free)} short of what is ordered` : `${amount(r.free)} free after open orders`;
  view.show(html`
    ${figures([["In store", `${amount(r.in_store)} ${r.uom}`, r.on_way > 0 ? `${amount(r.on_way)} on the way` : free, r.free < 0], [r.for_orders > 0 ? "Needed for open orders" : "Ordered by customers", amount(r.waiting + r.for_orders), r.on_way > 0 && free, r.on_way > 0 && r.free < 0],
      r.stocked ? ["Minimum stock", pieces(r, r.minimum), `Get more at ${pieces(r, r.order_at)}`] : ["Time from order to ready", days(r.lead_full.days)], r.more > 0 && [r.how === "buy" ? "Buy now" : "Make now", `${whole(r.more)} ${r.uom}`, "Covers open orders and a month's sales", true]])}
    ${card(`${r.name}: ${r.stocked ? "keep in stock" : r.how === "buy" ? "buy to order" : "make to order"}`, html`
      ${product ? html`<p>${r.why}. ${r.stocked && html`Forecast: ${trust(r.trust)}`}</p>` : r.used_in.length > 0 && table([["Used in", (u) => u.name], [`${r.uom} for one`, (u) => qty(Math.round(u.usage * 1e4) / 1e4), "num"], ["Expected a month", (u) => amount(u.per_month), "num"]], r.used_in, "")}
      ${r.stocked && r.per_month > 0 && html`<h4>How the levels are worked out</h4>${working(r)}`}`, {
      actions: may() && html`${product && button("Change", "rule")}${r.stocked && button("Use these levels", "use", {}, "primary")}`,
    })}
    ${product && html`<div class="grid-2">
      ${card("Ordered each month", r.past.length ? columnChart(r.past.slice(-12).map((p) => ({ label: month(p.month), value: p.qty })), whole) : empty("No full month yet."), { note: "Everyone, including large single orders" })}
      ${card("Expected each month", r.stocked ? columnChart(r.sales_next.map((q, n) => ({ label: month(plan.coming[n]), value: q })), whole) : empty("Not forecast, because it is made to order."), { note: r.stocked && "Regular customers, one by one, and the rest together" })}</div>
      ${large.length > 0 && card("Large single orders", table([["Order", (o) => html`${o.number}<span class="sub">${o.customer}, ${date(o.day)}</span>`], ["Quantity", (o) => qty(o.qty), "num"], ["Still to send", (o) => (o.left ? qty(o.left) : "–"), "num"], ["If it had been cancelled", longer]], large, ""), { note: "Left out of the forecast" })}
      ${card("Customers", table([
        ["Customer", (c) => c.name || "Counter sales"], ["Buys", (c) => html`${HABITS[c.kind]}<span class="sub">${c.of ? `${c.bought_in} of the last ${c.of} months` : "First order this month"}</span>`], ["Average a month", (c) => amount(c.average), "num"],
        ["Expected next month", (c) => (c.next ? amount(c.next[1]) : "–"), "num"], ["Worked out from", (c) => (c.next ? html`${c.said.length && c.said_rate.ok ? "What they say, corrected" : (c.method === "growth over the last year" ? "Trend over the last year" : c.method[0].toUpperCase() + c.method.slice(1))}<span class="sub">${saysMore(c)}</span>` : c.kind === "stopped" ? "Left out" : !r.stocked ? "Not forecast" : "Counted with the other small buyers")], ["Forecast", (c) => (c.next ? trust(c.trust) : "–")],
      ], r.customers, "No orders yet."))}`}
    ${card("Time from order to ready, with nothing in store", table([["Step", (s) => s.name], ["Takes", (s) => days(s.days), "num"]], r.lead_full.chain, ""), { note: `${days(r.lead_full.days)} in all, along the slowest path` })}`);
  view.actions = {
    use: () => useLevels(view, [r.id]),
    open: ({ id: other }) => view.go(itemScreen, other),
    rule: () => openForm({
      title: r.name, note: `The figures suggest: ${r.suggested === "stock" ? "keep in stock" : "make to order"}.`,
      fields: [
        { name: "customer_id", label: "For", type: "select", blank: "The whole product", options: r.customers.filter((c) => c.id).map((c) => [c.id, `${c.name} only`]) },
        { name: "policy", label: "What to do", type: "select", required: true, options: [["auto", "Follow the suggestion"], ["stock", "Keep in stock"], ["order", "Make to order"]] },
      ],
      onSubmit: (data) => view.post("/rules", { ...data, item_id: r.id }).then(view.reload),
    }),
  };
}

const money = (rows) => (can("finance.read") ? rows : []);
let played = false;
const tabs = () => [...(played ? [["simulation", "Simulation", simulationTab]] : []), ...money([["risks", "Risks and cash", risksTab]]), ["products", "Products", productsTab], ["materials", "Materials", materialsTab], ["production", "Production order", productionTab], ["customers", "Customers", customersTab], ...money([["whatif", "What if", whatIfTab], ["record", "How often right", recordTab]])];

export const render = async (container, ctx) => {
  played = can("finance.read") && (await api(`${BASE}/simulated`).catch(() => ({ played: false }))).played; // only a company that was simulated has this tab
  return screens({ base: BASE, tabs: tabs() })(container, ctx);
};
