// Item lines shared by sales orders, quotes and purchase orders.
import { can } from "./api.js";
import { GST_RATES } from "./india.js";
import { html, money } from "./ui.js";

/** The repeating "Items" group of an order form. */
export const itemLines = (items, price, priceLabel, initial) => ({
  name: "lines", label: "Items", initial, rows: [
    { name: "item_id", label: "Item", type: "select", required: true, lead: true, options: items.map((i) => [i.id, `${i.name} (${i.sku})`]) },
    { name: "qty", label: "Quantity", type: "number", required: true, value: 1 },
    { name: price, label: priceLabel, type: "number", required: true },
    { name: "tax_rate", label: "GST", type: "select", required: true, value: "18", options: GST_RATES },
  ],
});

/** Choosing an item fills in its usual price and GST rate. */
export function fillPrice(line, items, price, source) {
  const item = items.find((i) => i.id === line.querySelector('[name="item_id"]').value);
  if (!item) return;
  line.querySelector(`[name="${price}"]`).value = Number(item[source]) || "";
  const rate = line.querySelector('[name="tax_rate"]');
  const usual = String(Number(item.tax_rate));
  if (![...rate.options].some((o) => o.value === usual)) rate.add(new Option(`${usual}%`, usual));
  rate.value = usual;
}

/** Price lists: item id → price list → its entries, largest quantity last. The server works out each price. */
export async function priceList(view) {
  const list = new Map();
  for (const p of (await view.api("/api/v1/sales/prices")).prices) {
    if (!list.has(p.item_id)) list.set(p.item_id, {});
    (list.get(p.item_id)[p.tier] ||= []).push(p);
  }
  return list;
}
/** What this quantity costs a customer on this price list. An item without an entry has its usual selling price. */
export function priceFor(item, amount, tier, prices) {
  const entry = prices.get(item.id)?.[tier || "standard"]?.filter((p) => p.min_qty <= Number(amount || 0)).pop();
  return entry ? entry.price : Number(item.selling_price);
}

/** Keep the prices of a sales form right when the customer, item or quantity changes. A price typed by hand stays. */
export function sellingPrices(items, customers, prices) {
  return (name, scope) => {
    const form = scope.closest("form");
    if (!["customer_id", "item_id", "qty"].includes(name)) return;
    const tier = customers.find((c) => c.id === form.querySelector('[name="customer_id"]').value)?.price_tier;
    for (const line of scope === form ? form.querySelectorAll(".line") : [scope]) {
      const item = items.find((i) => i.id === line.querySelector('[name="item_id"]').value);
      if (!item) continue;
      const box = line.querySelector('[name="unit_price"]');
      if (name === "item_id") fillPrice(line, items, "unit_price", "selling_price");
      else if (box.value !== "" && box.value !== line.dataset.filled) continue;
      box.value = priceFor(item, line.querySelector('[name="qty"]').value, tier, prices) || "";
      line.dataset.filled = box.value;
    }
  };
}

/** Warnings for lines that would sell below cost. `keep` is the share of the price left after a discount. */
export function belowCost(lines, items, keep = 1) {
  if (!can("inventory.read")) return [];
  return lines.map((l) => {
    const item = items.find((i) => i.id === l.item_id);
    if (!item || !l.unit_price) return "";
    const cost = item.on_hand > 0 && item.stock_value > 0 ? item.stock_value / item.on_hand : Number(item.standard_cost);
    const price = Number(l.unit_price) * keep;
    return round(price) < round(cost) && html`<span class="sub late">${item.name}: ${money(price)} is below its cost of ${money(cost)}. You can still save this.</span>`;
  });
}

/** Warehouses that goods are sold from, with the main one first. */
export const stores = (warehouses) => warehouses.filter((w) => w.warehouse_type === "standard").sort((a, b) => (b.code === "MAIN") - (a.code === "MAIN"));
export const storeField = (warehouses, name, label) => {
  const options = stores(warehouses).map((w) => [w.id, w.name]);
  return { name, label, type: "select", required: true, value: options[0]?.[0], options };
};
/** What each of these warehouses holds: warehouse id → item id → item, with on_hand and available for that place alone. */
export async function stockByStore(view, warehouses) {
  const lists = await Promise.all(stores(warehouses).map(async (w) => [w.id, (await view.api(`/api/v1/inventory/items?warehouse_id=${encodeURIComponent(w.id)}`)).items]));
  return new Map(lists.map(([id, items]) => [id, new Map(items.map((i) => [i.id, i]))]));
}
export const inUse = (rows) => rows.filter((r) => Number(r.is_active));

const round = (n) => Math.round((n + Number.EPSILON) * 100) / 100;
export function lineTotals(lines, price) {
  let net = 0;
  let tax = 0;
  for (const l of lines) {
    const base = round(Number(l.qty || 0) * Number(l[price] || 0));
    net += base;
    tax += round(base * Number(l.tax_rate || 0) / 100);
  }
  return { net, tax, total: round(net + tax) };
}

/** Check the lines and add each item's name, which is what documents print. */
export function toLines(lines, items, price) {
  if (!lines.length) throw new Error("Add at least one item.");
  return lines.map((l) => {
    if (!(Number(l.qty) > 0)) throw new Error("Quantities must be above zero.");
    const item = items.find((i) => i.id === l.item_id);
    return { ...l, description: item.name, qty: Number(l.qty), [price]: Number(l[price]), tax_rate: Number(l.tax_rate) };
  });
}

/** The next free code in a series, such as CUST-004. */
export function nextCode(prefix, rows) {
  const top = Math.max(0, ...rows.map((r) => Number((r.code.match(new RegExp(`^${prefix}-(\\d+)$`)) || [])[1] || 0)));
  return `${prefix}-${String(top + 1).padStart(3, "0")}`;
}
