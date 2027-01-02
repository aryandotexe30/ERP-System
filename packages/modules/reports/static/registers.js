import { bindPeriod, card, date, html, money, periodBar, printLink, query, sentence, table } from "./kit.js";

const total = (rows) => (rows.length ? `${money(rows.reduce((s, r) => s + r.total, 0))} in all` : "");
const kind = (r, usual) => r.kind !== usual && html`<span class="sub">${sentence(r.kind)}</span>`;

export async function registersTab(view) {
  const { sales, purchases } = await view.get(`/registers${query()}`);
  view.show(html`${periodBar()}
    ${card("Sales register", table([
      ["Date", (r) => date(r.date)], ["Invoice", (r) => html`${printLink("invoice", r.id, r.no, "")}${kind(r, "tax_invoice")}`], ["Customer", (r) => r.party], ["GSTIN", (r) => r.gstin || "–"],
      ["Taxable", (r) => money(r.taxable), "num"], ["CGST", (r) => money(r.cgst), "num"], ["SGST", (r) => money(r.sgst), "num"], ["IGST", (r) => money(r.igst), "num"], ["Total", (r) => money(r.total), "num"],
    ], sales, { search: "Find an invoice or customer", export: "Sales register", empty: "No sales in this period." }), { note: total(sales) })}
    ${card("Purchase register", table([
      ["Date", (r) => date(r.date)], ["Bill", (r) => html`${r.no}${kind(r, "bill")}`], ["Their number", (r) => r.their_no || "–"], ["Supplier", (r) => r.party], ["GSTIN", (r) => r.gstin || "–"],
      ["Taxable", (r) => money(r.taxable), "num"], ["GST", (r) => money(r.tax), "num"], ["TDS", (r) => money(r.tds), "num"], ["Total", (r) => money(r.total), "num"],
    ], purchases, { search: "Find a bill or supplier", export: "Purchase register", empty: "No purchases in this period." }), { note: total(purchases) })}`);
  bindPeriod(view);
}
