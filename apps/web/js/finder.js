// "Find anything": screens, customers, suppliers, items, orders and invoices from one box.
import { api, can } from "./api.js";
import { html, icon, rupees } from "./ui.js";

const SOURCES = [
  ["sales.read", "/api/v1/sales/customers", (d) => d.customers.map((c) => [c.name, "Customer", "users", `#/sales/customers?q=${encodeURIComponent(c.name)}`, `${c.code} ${c.phone} ${c.gstin}`])],
  ["inventory.read", "/api/v1/inventory/items", (d) => d.items.map((i) => [i.name, `Item ${i.sku}`, "boxes", `#/inventory/items?q=${encodeURIComponent(i.sku)}`, `${i.barcode} ${i.category}`])],
  ["finance.read", "/api/v1/finance/ar/invoices", (d) => d.invoices.map((i) => [i.invoice_no, `${i.customer_name}, ${rupees(i.grand_total)}`, "wallet", `#/finance/invoices?q=${encodeURIComponent(i.invoice_no)}`, ""])],
  ["sales.read", "/api/v1/sales/orders", (d) => d.orders.map((o) => [o.order_no, `${o.customer_name}, ${rupees(o.grand_total)}`, "sales", `#/sales/orders?q=${encodeURIComponent(o.order_no)}`, ""])],
  ["procurement.read", "/api/v1/procurement/vendors", (d) => d.vendors.map((v) => [v.name, "Supplier", "factory", `#/procurement/suppliers?q=${encodeURIComponent(v.name)}`, `${v.code} ${v.phone} ${v.gstin_tax_id}`])],
  ["procurement.read", "/api/v1/procurement/purchase-orders", (d) => d.purchase_orders.map((p) => [p.po_no, `${p.vendor_name}, ${rupees(p.grand_total)}`, "truck", `#/procurement/orders?q=${encodeURIComponent(p.po_no)}`, ""])],
];

export function openFinder(nav, navigate) {
  let entries = nav.map((n) => [n.name, "Screen", n.icon, n.route, ""]);
  let shown = [];
  let at = 0;
  const dialog = document.createElement("dialog");
  dialog.className = "finder";
  dialog.innerHTML = html`<input type="text" role="combobox" aria-expanded="true" aria-controls="find-list" placeholder="Customer, item, invoice number, phone…" aria-label="Find anything"><ul id="find-list" role="listbox"></ul>`;
  document.body.append(dialog);
  const input = dialog.querySelector("input");
  const list = dialog.querySelector("ul");

  const mark = () => {
    [...list.children].forEach((li, i) => li.setAttribute("aria-selected", String(i === at)));
    list.children[at]?.scrollIntoView({ block: "nearest" });
  };
  const draw = () => {
    const wanted = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    shown = entries.filter((e) => wanted.every((w) => `${e[0]} ${e[1]} ${e[4]}`.toLowerCase().includes(w))).slice(0, 12);
    at = 0;
    list.innerHTML = shown.length ? html`${shown.map(([name, kind, pic], i) => html`<li role="option" data-i="${i}">${icon(pic)}<span>${name}</span><span>${kind}</span></li>`)}` : html`<li class="muted">Nothing matches "${input.value}"</li>`;
    if (shown.length) mark();
  };
  const pick = (i) => {
    if (!shown[i]) return;
    dialog.close();
    navigate(shown[i][3]);
  };
  input.oninput = draw;
  input.onkeydown = (e) => {
    if (e.key === "ArrowDown") at = Math.min(at + 1, shown.length - 1);
    else if (e.key === "ArrowUp") at = Math.max(at - 1, 0);
    else if (e.key === "Enter") return pick(at);
    else return undefined;
    e.preventDefault();
    return mark();
  };
  dialog.onclick = (e) => {
    const li = e.target.closest("[data-i]");
    if (li) pick(Number(li.dataset.i));
    else if (e.target === dialog) dialog.close();
  };
  dialog.addEventListener("close", () => dialog.remove());
  draw();
  dialog.showModal();
  for (const [permission, path, read] of SOURCES) {
    if (can(permission)) api(path).then((d) => { entries = entries.concat(read(d)); draw(); }, () => {});
  }
}
