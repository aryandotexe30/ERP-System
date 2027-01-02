import { can } from "./api.js";
import { GST_RATES } from "./india.js";
import { badge, button, card, changed, dateTime, facts, figures, html, meter, money, notesLink, openForm, qty, rupees, screens, sentence, table } from "./ui.js";
import { inUse, nextCode } from "./order_lines.js";

const write = () => can("inventory.write");
const isLow = (i) => i.reorder_level > 0 && i.available <= i.reorder_level;
const UNITS = ["PCS", "KG", "GM", "MTR", "LTR", "BOX", "SET", "SQM", "TON"].map((u) => [u, u]);
const MOVES = { grn: "Received from supplier", sale: "Sold", opening: "Opening stock", production: "Production", issue: "Issued", transfer_in: "Moved in", transfer_out: "Moved out", cycle_count: "Corrected after a count", return: "Returned", adjustment: "Adjusted" };
const moveName = (type) => MOVES[type] || sentence(type);

/** Add an item, or change the one given. */
function itemForm(view, items, item) {
  const fields = [
      { name: "name", label: "Name", required: true, wide: true },
      { name: "sku", label: "Item code", required: true, value: nextCode("ITEM", items.map((i) => ({ code: i.sku }))), help: "Keep this one or type your own" },
      { name: "category", label: "Category", value: "General", required: true },
      { name: "selling_price", label: "Selling price ₹, before GST", type: "number" },
      { name: "standard_cost", label: "Cost ₹", type: "number" },
      { name: "tax_rate", label: "GST", type: "select", required: true, value: "18", options: GST_RATES },
      { name: "hsn_sac", label: "HSN code", placeholder: "8413" },
      { name: "uom", label: "Unit", type: "select", required: true, value: "PCS", options: UNITS },
      { name: "reorder_level", label: "Warn me at", type: "number", help: "Shows as low at this quantity" },
      { name: "barcode", label: "Barcode", placeholder: "Same as the item code" },
      { name: "can_be_sold", label: "We sell this item", type: "checkbox", value: true },
      { name: "track_batch", label: "Track batches", type: "checkbox" }, { name: "track_serial", label: "Track serial numbers", type: "checkbox" },
      ...(item ? [{ name: "is_active", label: "In use. Untick to hide it from new orders", type: "checkbox" }] : []),
  ];
  const rate = item && String(Number(item.tax_rate));
  openForm({
    title: item ? `Change ${item.name}` : "New item", submit: item ? "Save changes" : "Add item", fields, values: item ? { ...item, tax_rate: rate, can_be_sold: Number(item.can_be_sold), is_active: Number(item.is_active), track_batch: Number(item.track_batch), track_serial: Number(item.track_serial) } : {},
    onSubmit: async (d) => {
      if (items.some((i) => i !== item && i.sku === d.sku.toUpperCase())) throw new Error(`The code ${d.sku.toUpperCase()} is already used.`);
      if (item) await view.patch(`/items/${item.id}`, changed(fields, { ...item, tax_rate: rate }, d));
      else await view.post("/items", { barcode: d.sku, ...d });
      view.toast(item ? "Changes saved" : `${d.name} added`);
      view.reload();
    },
  });
}

function countForm(view, item, stores) {
  openForm({
    title: `Count ${item.name}`, submit: "Save count", note: "Enter what is really on the shelf. Any difference is corrected in stock and in the accounts.",
    fields: [{ name: "warehouse_id", label: "Warehouse", type: "select", required: true, value: stores[0]?.[0], options: stores }, { name: "counted_qty", label: `Counted, in ${item.uom}`, type: "number", required: true }],
    onSubmit: async (d) => {
      const r = await view.post("/cycle-counts", { ...d, item_id: item.id });
      const gap = Number(r.variance_qty);
      view.toast(gap ? `Stock corrected by ${gap > 0 ? "+" : ""}${qty(gap)} ${item.uom}` : "The count matches. Nothing changed.");
      view.reload();
    },
  });
}

function moveForm(view, item, stores) {
  openForm({
    title: `Move ${item.name}`, submit: "Move stock", note: `${qty(item.available)} ${item.uom} free to move.`,
    fields: [{ name: "from_warehouse_id", label: "From", type: "select", required: true, value: stores[0]?.[0], options: stores }, { name: "to_warehouse_id", label: "To", type: "select", required: true, options: stores },
      { name: "qty", label: "Quantity", type: "number", required: true }, ...(item.track_batch ? [{ name: "batch_no", label: "Batch", required: true }] : [])],
    onSubmit: async (d) => {
      if (d.from_warehouse_id === d.to_warehouse_id) throw new Error("Choose two different warehouses.");
      if (!(Number(d.qty) > 0)) throw new Error("Enter a quantity above zero.");
      await view.post("/transfers", { ...d, item_id: item.id });
      view.toast("Stock moved");
      view.reload();
    },
  });
}
const storeOptions = (warehouses) => warehouses.map((w) => [w.id, w.name]);

async function itemsTab(view) {
  const [{ items }, { warehouses }] = await Promise.all([view.get("/items"), view.get("/warehouses")]);
  const low = items.filter(isLow);
  const stores = storeOptions(warehouses);
  view.show(html`
    ${figures([["Items", items.length], ["Stock value", rupees(items.reduce((s, i) => s + i.stock_value, 0))], ["Running low", low.length, low.slice(0, 2).map((i) => i.name).join(", "), low.length > 0], ["Out of stock", items.filter((i) => i.on_hand <= 0).length]])}
    ${card("Items", table([
      ["Item", (i) => html`${button(i.name, "open", { id: i.id })}`], ["Code", (i) => html`${i.sku}<span class="sub">${i.category}</span>${!Number(i.is_active) && badge("inactive", "Not in use")}`],
      ["In stock", (i) => html`${qty(i.on_hand)} ${i.uom}`, "num"], ["Set aside", (i) => (i.reserved ? qty(i.reserved) : "–"), "num"],
      ["Free to sell", (i) => html`<b>${qty(i.available)}</b>${isLow(i) && html`<span class="sub late">Low, reorder at ${qty(i.reorder_level)}</span>`}`, "num"],
      ["Selling price", (i) => (Number(i.selling_price) ? money(i.selling_price) : "–"), "num"], ["Value", (i) => rupees(i.stock_value), "num"],
      ["", (i) => write() && html`${button("Count", "count", { id: i.id })} ${button("Move", "move", { id: i.id })}`, "do"],
    ], items, { search: "Find an item, code or category", export: "Stock", empty: "No items yet. Add the things you buy, make and sell." }), { actions: write() && button("New item", "create", {}, "primary") })}`);
  const find = (id) => items.find((i) => i.id === id);
  view.actions = {
    create: () => itemForm(view, items), open: ({ id }) => view.go(itemScreen, id),
    count: ({ id }) => countForm(view, find(id), stores), move: ({ id }) => moveForm(view, find(id), stores),
  };
}

async function itemScreen(view, id) {
  const [{ items }, { warehouses }, { entries }] = await Promise.all([view.get("/items"), view.get("/warehouses"), view.get(`/ledger?item_id=${encodeURIComponent(id)}`)]);
  const i = items.find((x) => x.id === id);
  const stores = storeOptions(warehouses);
  const names = Object.fromEntries(stores);
  view.show(html`<section class="card"><div class="card-head"><div><h3>${i.name}</h3><p>${i.sku} · ${i.category}</p></div>
      <div class="actions">${button("All items", "back")}${notesLink("item", id)}${write() && html`${button("Change", "edit")}${button("Count", "count")}${button("Move", "move")}`}</div></div>
    ${facts([["In stock", `${qty(i.on_hand)} ${i.uom}`], ["Set aside for orders", i.reserved ? qty(i.reserved) : ""], ["Free to sell", qty(i.available)], ["Value", money(i.stock_value)], ["Selling price", Number(i.selling_price) ? money(i.selling_price) : ""],
      ["Cost", Number(i.standard_cost) ? money(i.standard_cost) : ""], ["GST", `${qty(i.tax_rate)}%`], ["HSN", i.hsn_sac], ["Barcode", i.barcode]])}
    ${i.reorder_level > 0 && html`<div style="max-width:420px">${meter(i.available, i.reorder_level * 2, isLow(i))}<p class="muted small mt-8">${isLow(i) ? "At or below" : "Above"} the reorder level of ${qty(i.reorder_level)} ${i.uom}</p></div>`}</section>
    ${card("Movements", movements(entries, () => i, names), { note: "The latest 100" })}`);
  view.actions = { back: () => view.go(itemsTab), edit: () => itemForm(view, items, i), count: () => countForm(view, i, stores), move: () => moveForm(view, i, stores) };
}

const movements = (entries, itemOf, stores, withItem = false) => table([
  ["When", (e) => dateTime(e.created_at)], ...(withItem ? [["Item", (e) => itemOf(e)?.name || ""]] : []),
  ["What happened", (e) => html`${moveName(e.movement_type)}${e.batch_no && html`<span class="sub">Batch ${e.batch_no}</span>`}`], ["Warehouse", (e) => stores[e.warehouse_id]],
  ["Change", (e) => html`<b>${Number(e.qty_delta) > 0 ? "+" : "−"}${qty(Math.abs(e.qty_delta))}</b>`, "num"], ["Left there", (e) => qty(e.balance_qty_after), "num"], ["Value", (e) => money(Math.abs(e.total_value)), "num"],
], entries, { search: "Find a movement", export: "Stock movements", empty: "No movements yet." });

async function movesTab(view) {
  const [{ entries }, { items }, { warehouses }] = await Promise.all([view.get("/ledger"), view.get("/items"), view.get("/warehouses")]);
  const byId = Object.fromEntries(items.map((i) => [i.id, i]));
  view.show(card("Stock movements", movements(entries, (e) => byId[e.item_id], Object.fromEntries(storeOptions(warehouses)), true), { note: "The latest 100, across every warehouse" }));
}

const KINDS = { standard: ["active", "Stock"], transit: ["in_progress", "On the way"], quarantine: ["on_hold", "On hold"], scrap: ["draft", "Scrap"] };
async function storesTab(view) {
  const { warehouses } = await view.get("/warehouses");
  view.show(card("Warehouses", table([["Name", (w) => html`<b>${w.name}</b>`], ["Code", (w) => w.code], ["City", (w) => w.city || "–"], ["Used for", (w) => badge(...(KINDS[w.warehouse_type] || [w.warehouse_type]))]], warehouses), { actions: write() && button("New warehouse", "create", {}, "primary") }));
  view.actions = {
    create: () => openForm({
      title: "New warehouse", submit: "Add warehouse",
      fields: [{ name: "name", label: "Name", required: true, placeholder: "Bhosari godown" }, { name: "code", label: "Code", required: true, placeholder: "BHO" }, { name: "city", label: "City" },
        { name: "warehouse_type", label: "Used for", type: "select", required: true, value: "standard", options: Object.entries(KINDS).map(([k, [, label]]) => [k, label]) }],
      onSubmit: async (d) => {
        if (warehouses.some((w) => w.code === d.code.toUpperCase())) throw new Error("That code is already used.");
        await view.post("/warehouses", d);
        view.reload();
      },
    }),
  };
}

async function valueTab(view) {
  // The API works out the classes and stores them on the items each time it is asked.
  const { classification } = await view.get("/analytics/abc");
  const rows = classification.filter((c) => c.stock_value > 0);
  const share = (cls) => rows.filter((r) => r.abc_class === cls);
  view.show(html`${figures([["A", "Count often", "The first 70% of value"], ["B", "Count now and then", "The next 20%"], ["C", "Count rarely", "The last 10%"]].map(([cls, advice, note]) => [`Class ${cls}: ${note.toLowerCase()}`, share(cls).length, advice]))}
    ${card("Where your stock money sits", table([["Item", (r) => html`<b>${r.name}</b><span class="sub">${r.sku}</span>`], ["Class", (r) => r.abc_class], ["Share", (r) => html`<div style="min-width:120px">${meter(r.share_pct, 100)}</div>`], ["", (r) => `${r.share_pct}%`, "num"], ["Value", (r) => money(r.stock_value), "num"]],
      rows, { export: "Stock value", empty: "No stock yet." }))}`);
}

export const renderInventory = screens({
  base: "/api/v1/inventory",
  tabs: [["items", "Items", itemsTab], ["movements", "Movements", movesTab], ["warehouses", "Warehouses", storesTab], ["value", "Value", valueTab]],
});
