import { can } from "/js/api.js";
import { button, card, empty, facts, html, money, openForm, qty, sentence, table } from "/js/ui.js";
import { readFile } from "/modules/dms_portals/files.js";
import { writes } from "./shared.js";

const days = (n) => (n ? `${n} ${n === 1 ? "day" : "days"}` : "");

export async function catalogueTab(view) {
  const { items } = await view.get("/catalogue");
  view.show(card("Everything you sell", table([
    ["Item", (i) => button(i.name, "open", { id: i.id })],
    ["Code", (i) => html`${i.sku}${i.category && html`<span class="sub">${i.category}</span>`}`],
    ["Price", (i) => html`${i.price ? money(i.price) : html`<span class="late">No price</span>`}<span class="sub">a ${i.uom}${i.special_prices && ", special prices too"}</span>`, "num"],
    ["GST", (i) => `${qty(i.tax_rate)}%`, "num"],
    ["Comes from", (i) => html`${i.made_here ? "Made here" : "Bought"}${i.lead_time_days > 0 && html`<span class="sub">${days(i.lead_time_days)}</span>`}`],
    ["Other names", (i) => i.names || "", "num"], ["Packs", (i) => i.packs.join(", ")],
  ], items, { empty: empty("Items you sell show up here.", can("inventory.write") && html`<a class="btn" href="#/inventory/items?do=create">Add an item</a>`, "boxes"), search: "Find an item, code or category", export: "Catalogue" }),
  { note: "Customers' orders are matched against this list. Add the names and part numbers your customers use, and their orders are understood without help.", actions: can("inventory.write") && html`<a class="btn sm" href="#/inventory/items?do=create">Add an item</a>` }));
  view.actions = { open: ({ id }) => view.go(itemScreen, id) };
}

async function itemScreen(view, id) {
  const i = await view.get(`/catalogue/${id}`);
  const edit = can("inventory.write");
  const at = `/catalogue/${id}`;
  view.show(html`
    <section class="card"><div class="card-head"><div><h3>${i.name}</h3><p>${i.sku}${i.category && html`, ${i.category}`}</p></div><div class="actions">${button("All items", "back")}${edit && button("Edit", "edit", {}, "primary")}</div></div>
      ${i.picture && html`<img class="preview" src="${i.picture}" alt="${i.name}" style="max-height:260px;margin:0">`}
      ${facts([["Price", i.price > 0 && `${money(i.price)} a ${i.uom}`], ["GST", `${qty(i.tax_rate)}%`], ["HSN", i.hsn_sac], ["Free in the store", `${qty(i.stock)} ${i.uom}`], ["Usual time to get", days(i.lead_time_days)]])}
      ${i.details && html`<p style="white-space:pre-line">${i.details}</p>`}</section>
    ${card("What customers call it", table([
      ["Name or part number", (n) => n.name], ["Used by", (n) => n.customer || "Everyone"], ["Where it came from", (n) => (n.learned ? "Learned when someone matched an order" : "Typed in")],
      ["", (n) => writes() && button("Remove", "unname", { id: n.id }), "do"],
    ], i.names, "None yet. When you match a line of an order to this item, the customer's name for it is kept here."), { actions: writes() && button("Add a name", "name") })}
    <div class="grid-2">
      ${card("Packs", table([["Unit", (p) => p.unit], [`Holds`, (p) => `${qty(p.holds)} ${i.uom}`, "num"], ["", (p) => edit && button("Remove", "unpack", { unit: p.unit }), "do"]], i.packs, `Orders are counted in ${i.uom}. Add a pack if customers order by the box or set.`), { actions: edit && button("Add a pack", "pack") })}
      ${card("Special prices", table([["Price group", (p) => sentence(p.tier)], ["From quantity", (p) => qty(p.min_qty), "num"], ["Price", (p) => money(p.price), "num"]], i.prices, "Everyone pays the usual price. Add one for a price group or a larger quantity."), { actions: edit && button("Add a price", "price") })}
    </div>`);
  const then = (promise) => promise.then(view.reload);
  view.actions = {
    back: () => view.go(catalogueTab),
    name: () => openForm({
      title: "What do customers call it?",
      fields: [{ name: "name", label: "Name or part number", required: true, wide: true }, { name: "customer_id", label: "Used by", type: "select", blank: "Everyone", options: i.customers.map((c) => [c.id, c.name]), wide: true }],
      onSubmit: (d) => then(view.post(`${at}/names`, d)),
    }),
    unname: (n) => then(view.api(`/api/v1/po-automation${at}/names/${n.id}`, { method: "DELETE" })),
    pack: () => openForm({ title: "Add a pack", fields: [{ name: "unit", label: "Unit", placeholder: "Box", required: true }, { name: "holds", label: `How many ${i.uom} it holds`, type: "number", required: true }], onSubmit: (d) => then(view.post(`${at}/packs`, d)) }),
    unpack: (p) => then(view.post(`${at}/packs`, { unit: p.unit, holds: 0 })),
    price: () => openForm({
      title: "Add a price", note: "Customers belong to a price group. You set it on the customer.",
      fields: [{ name: "tier", label: "Price group", type: "select", required: true, options: i.tiers.map((t) => [t, sentence(t)]) }, { name: "min_qty", label: "From quantity", type: "number", value: 1 }, { name: "price", label: `Price for one ${i.uom}, before GST (₹)`, type: "number", required: true }],
      onSubmit: (d) => then(view.post(`${at}/prices`, d)),
    }),
    edit: () => openForm({
      title: i.name, values: i,
      fields: [{ name: "price", label: "Price before GST (₹)", type: "number", required: true }, { name: "lead_time_days", label: "Usual days to get it", type: "number" }, { name: "details", label: "Details for your team", type: "textarea", wide: true }, { name: "picture", label: "Picture, up to 2 MB", type: "file", accept: ".png,.jpg,.jpeg,.webp", wide: true }],
      onSubmit: async ({ picture, ...d }) => then(view.post(`${at}/card`, { price: d.price, lead_time_days: d.lead_time_days || 0, details: d.details || "", ...(picture && { picture_base64: (await readFile(picture, 2 * 1024 * 1024)).content_base64 }) })),
    }),
  };
}
