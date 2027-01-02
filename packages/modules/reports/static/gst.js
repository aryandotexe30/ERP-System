import { bindPeriod, card, date, figures, html, money, periodBar, printLink, qty, query, rupees, statement, table } from "./kit.js";

const taxes = [["Taxable", (r) => money(r.taxable), "num"], ["CGST", (r) => money(r.cgst), "num"], ["SGST", (r) => money(r.sgst), "num"], ["IGST", (r) => money(r.igst), "num"]];
const invoiceColumns = (label) => [
  [label, (r) => printLink("invoice", r.id, r.invoice_no, "")], ["Date", (r) => date(r.date)], ["Customer", (r) => r.customer], ["GSTIN", (r) => r.gstin || "–"],
  ["Place of supply", (r) => r.place], ["Rate", (r) => `${r.rate}%`, "num"], ...taxes, ["Invoice total", (r) => money(r.total), "num"]];

export async function gstTab(view) {
  const g = await view.get(`/gst${query()}`);
  const s = g.sales;
  view.show(html`${periodBar()}
    ${figures([["GST on your sales", rupees(s.tax)], ["GST on your purchases", rupees(g.purchases.credit)], [g.net > 0 ? "GST to pay" : "Credit to carry forward", rupees(Math.abs(g.net))], ["TDS to deposit", rupees(g.tds)]])}
    <div class="grid-2">
      ${card("GST on sales", statement([["Taxable sales, less returns", s.taxable], ["CGST", s.cgst], ["SGST", s.sgst], ["IGST", s.igst], ["Total GST", s.tax, "total"]]))}
      ${card("What you pay", statement([["GST on sales", s.tax], [`Less GST on purchases of ${rupees(g.purchases.taxable)}`, -g.purchases.credit], [g.net > 0 ? "To pay" : "Credit to carry forward", Math.abs(g.net), "total"]]), { note: g.purchases.unbilled > 0 ? `Before any credit left from earlier months. A further ${rupees(g.purchases.unbilled)} of GST on expenses has no supplier bill entered, so it is not taken off` : "Before any credit left from earlier months" })}
    </div>
    ${card("Sales to businesses with a GSTIN", table(invoiceColumns("Invoice"), g.registered, { search: "Find an invoice or GSTIN", export: "GST sales to businesses", empty: "None in this period." }), { note: "For the B2B part of GSTR-1" })}
    ${card("Sales to everyone else", table([["Place of supply", (r) => r.place], ["Rate", (r) => `${r.rate}%`, "num"], ["Invoices", (r) => r.count, "num"], ...taxes], g.consumers, { export: "GST sales to consumers", empty: "None in this period." }), { note: "For the B2C part of GSTR-1. Large sales to other states are listed one by one there" })}
    ${card("Credit notes", table(invoiceColumns("Credit note"), g.credit_notes, { export: "GST credit notes", empty: "None in this period." }))}
    ${card("Summary by HSN code", table([["HSN", (r) => r.hsn || html`<span class="late">Missing</span>`], ["Goods or service", (r) => r.description], ["Quantity", (r) => `${qty(r.qty)} ${r.uom}`, "num"], ["Rate", (r) => `${r.rate}%`, "num"], ...taxes], g.hsn, { export: "HSN summary", empty: "None in this period." }),
      { note: g.no_hsn ? "Some lines have no HSN code. Add it to the item in Stock before filing" : "Returns are taken off" })}
    <p class="muted small">Your accountant can file from these Excel files. Nothing is sent to the GST portal from here. Check the credit against GSTR-2B before claiming it.</p>`);
  bindPeriod(view);
}
