import { badge, base64, bindMonth, button, can, card, date, empty, figures, gstMonth, html, money, monthBar, openForm, rupees, table } from "./kit.js";

const HOW = {
  same: ["matched", "Matches", ""],
  amount: ["variance", "Amounts differ", "Check the bill, or ask the supplier to correct it"],
  number: ["partial", "Number differs", "Same supplier and amounts, but another invoice number"],
  gstin: ["partial", "GSTIN differs", "The supplier used its GSTIN of another state"],
  missing: ["overdue", "Not in your books", "Enter the bill if the purchase is yours"],
};
const KIND = { credit: "Credit note", debit: "Debit note" };

export async function gstr2bTab(view) {
  const g = await view.get(`/gstr2b/${gstMonth.value}`);
  const write = can("finance.write");
  const add = (label, tone) => write && button(label, "file", {}, tone);
  const count = (how) => g.rows.filter((r) => r.how === how).length;
  const look = g.rows.filter((r) => r.how !== "same").length;
  const documents = (rows) => table([
    ["Invoice", (r) => html`<b>${r.doc.no}</b><span class="sub">${[KIND[r.doc.kind], date(r.doc.date)].filter(Boolean).join(", ")}</span>`], ["Supplier", (r) => html`${r.doc.supplier || r.bill?.supplier || ""}<span class="sub">${r.doc.gstin}</span>`],
    ["Taxable", (r) => money(r.doc.taxable), "num"], ["GST in 2B", (r) => html`${money(r.tax)}${!r.doc.available && html`<span class="sub late" title="${r.doc.reason}">No credit</span>`}`, "num"],
    ["Your bill", (r) => (r.bill ? html`${r.bill.no}<span class="sub">${[r.bill.their_no && `Their no. ${r.bill.their_no}`, date(r.bill.date)].filter(Boolean).join(", ")}</span>` : "–")], ["Differs by", (r) => (r.difference ? html`<span class="late">${money(r.difference)}</span>` : r.bill ? "–" : ""), "num"],
    ["", (r) => { const [tone, label, help] = HOW[r.how]; return html`${badge(tone, label)}${help && html`<span class="sub">${help}</span>`}`; }],
  ], [...rows].sort((a, b) => (a.how === "same") - (b.how === "same")), { search: "Find a number, supplier or GSTIN", export: `GSTR-2B check ${gstMonth.value}`, empty: "No invoices in this file." });

  view.show(html`${monthBar()}
    ${g.file ? html`
      ${figures([["GST in GSTR-2B you may claim", rupees(g.credit_total), g.blocked ? `${rupees(g.blocked)} more is marked as no credit` : ""], ["Matched to your bills", `${count("same")} of ${g.rows.length}`], ["To look at", look, "", look > 0], ["Your bills not in GSTR-2B", rupees(g.waiting.reduce((s, b) => s + b.tax, 0)), `${g.waiting.length} ${g.waiting.length === 1 ? "bill" : "bills"}`, g.waiting.length > 0]])}
      ${g.file.not_read && card("Check these by hand", html`<p>${badge("partial", "Not compared")} The file also has parts that are not compared here: ${g.file.not_read}. These are corrections to earlier invoices, imports or credit passed on by a head office.</p>`)}
      ${card("What your suppliers reported", documents(g.rows), { note: `From ${g.file.name}, added ${date(g.file.at.slice(0, 10))}`, actions: add("Replace the file") })}
      ${card("In your books, but not in GSTR-2B", table([["Bill", (b) => html`<b>${b.no}</b>${b.kind === "credit" && html`<span class="sub">Return to the supplier</span>`}${b.their_no && html`<span class="sub">Their no. ${b.their_no}</span>`}`], ["Date", (b) => html`${date(b.date)}${b.late && html`<span class="sub late">From an earlier month</span>`}`], ["Supplier", (b) => html`${b.supplier}<span class="sub">${b.gstin}</span>`], ["Taxable", (b) => money(b.taxable), "num"], ["GST", (b) => money(b.tax), "num"]],
        g.waiting, { export: `Bills not in GSTR-2B ${gstMonth.value}`, empty: "Every bill is there." }), { note: "Ask these suppliers to report the invoice. Until they do, the credit can't be claimed" })}`
    : card("GSTR-2B for this month", empty("GSTR-2B is the government's list of what your suppliers reported. Add the file to see which bills match, which differ and which suppliers have not reported yet.", add("Add GSTR-2B file", "primary")))}
    <p class="muted small">Download the file from the GST portal under Returns, GSTR-2B, as JSON or Excel. Amounts within ₹1 count as the same. Bills on which you pay the GST yourself (reverse charge) and suppliers without a GSTIN are not compared.</p>`);
  bindMonth(view);
  view.actions = {
    file: () => openForm({
      title: "Add the GSTR-2B file", submit: "Compare with my bills", note: "The JSON or Excel file for this month from the GST portal. A newer file takes the place of the earlier one.",
      fields: [{ name: "file", label: "GSTR-2B file", type: "file", accept: ".json,.xlsx", required: true }],
      onSubmit: async ({ file }) => {
        if (!file) throw new Error("Choose the file.");
        const r = await view.post(`/gstr2b/${gstMonth.value}`, { name: file.name, content: await base64(file) });
        view.toast(`${r.rows.filter((x) => x.how === "same").length} of ${r.rows.length} invoices match your bills`);
        return view.reload();
      },
    }),
  };
}
