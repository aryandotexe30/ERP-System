// Item lines shared by sales orders, quotes and purchase orders.
import { GST_RATES } from "./india.js";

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
