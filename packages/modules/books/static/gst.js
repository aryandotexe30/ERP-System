import { badge, bindMonth, button, can, card, date, figures, gstMonth, html, money, monthBar, openForm, printLink, qty, rupees, save, statement, table } from "./kit.js";

const HEADS = [["igst", "IGST"], ["cgst", "CGST"], ["sgst", "SGST"]];
const name = Object.fromEntries(HEADS);
const taxes = [["Taxable", (r) => money(r.taxable), "num"], ...HEADS.map(([h, label]) => [label, (r) => money(r[h]), "num"])];
const agree = (ok) => (ok ? badge("matched", "Agrees with the ledger") : badge("variance", "Differs from the ledger"));
const checksCard = (checks) => checks.length > 0 && card("Look at these first", html`${checks.map((c) => html`<p>${c.level === "stop" ? badge("overdue", "Fix") : badge("partial", "Check")} ${c.text}</p>`)}`);
const documents = (rows, label) => table([
  [label, (r) => printLink("invoice", r.id, r.no, "")], ["Date", (r) => date(r.date)], ["Customer", (r) => html`${r.customer}<span class="sub">${r.gstin}</span>`], ["Place of supply", (r) => r.place_name], ["Rates", (r) => r.rates.map((x) => `${x.rate}%`).join(", ")], ...taxes, ["Total", (r) => money(r.value), "num"],
], rows, { search: "Find a number, customer or GSTIN", export: `GSTR-1 ${label} ${gstMonth.value}`, empty: "None this month." });
const hsnTable = (rows, label) => table([["HSN or SAC", (r) => r.hsn || html`<span class="late">Missing</span>`], ["Goods or service", (r) => r.what], ["Quantity", (r) => (r.unit === "NA" ? "–" : `${qty(r.qty)} ${r.unit}`), "num"], ["Rate", (r) => `${r.rate}%`, "num"], ...taxes], rows, { export: `GSTR-1 HSN ${label} ${gstMonth.value}`, empty: "None this month." });

export async function gstr1Tab(view) {
  const g = await view.get(`/gstr1/${gstMonth.value}`);
  const t = g.totals;
  const stopped = g.checks.some((c) => c.level === "stop") || !g.agrees.ok;
  const nilName = { INTRB2B: "Other states, with GSTIN", INTRB2C: "Other states, no GSTIN", INTRAB2B: "Your state, with GSTIN", INTRAB2C: "Your state, no GSTIN" };
  view.show(html`${monthBar()}
    ${figures([["Invoices and notes", g.count], ["Taxable sales, less returns", rupees(t.taxable)], ["GST on sales", rupees(t.igst + t.cgst + t.sgst)]])}
    ${checksCard(g.checks)}
    <div class="grid-2">
      ${card("Totals for the month", statement([["Taxable sales, less returns", t.taxable], ["IGST", t.igst], ["CGST", t.cgst], ["SGST", t.sgst], ["Total GST", t.igst + t.cgst + t.sgst, "total"]]), { actions: agree(g.agrees.ok) })}
      ${card("File for your accountant", html`<p>The month's figures in the layout of the GST portal's GSTR-1 file, to check and upload there. Nothing is filed from here, and this is not proof of filing.</p>
        <p class="mt-12">${stopped ? html`<span class="late">Fix the points marked above to make the file.</span>` : button("Download GSTR-1 file", "file", {}, "primary")}</p>`)}
    </div>
    ${g.other_entries.length > 0 && card("Entries on the GST accounts that are not invoices", table([["Entry", (e) => e.no], ["Date", (e) => date(e.date)], ["What for", (e) => e.what], ["GST", (e) => money(e.amount), "num"]], g.other_entries), { note: "These are not in the figures above. Ask your accountant whether they belong in the return" })}
    ${card("Sales to businesses with a GSTIN", documents(g.parts.b2b, "Invoice"), { note: "Table 4" })}
    ${g.parts.b2cl.length > 0 && card("Large sales to consumers in other states", documents(g.parts.b2cl, "Large invoice"), { note: "Table 5, above ₹1 lakh each" })}
    ${card("Other sales to consumers", table([["Place of supply", (r) => r.place_name], ["Rate", (r) => `${r.rate}%`, "num"], ...taxes], g.b2cs, { export: `GSTR-1 consumers ${gstMonth.value}`, empty: "None this month." }), { note: "Table 7, less returns" })}
    ${Object.keys(g.nil).length > 0 && card("Sales at 0%", statement(Object.entries(g.nil).map(([k, v]) => [nilName[k], v])), { note: "Table 8" })}
    ${card("Credit and debit notes", documents([...g.parts.cdnr, ...g.parts.cdnur], "Note"), { note: "Table 9B. Returns by other consumers are taken off table 7" })}
    ${card("HSN summary, buyers with a GSTIN", hsnTable(g.hsn.b2b, "B2B"), { note: "Table 12" })}
    ${card("HSN summary, other buyers", hsnTable(g.hsn.b2c, "B2C"), { note: "Table 12" })}
    ${card("Documents issued", table([["Kind", (d) => d.name], ["First", (d) => d.first], ["Last", (d) => d.last], ["Numbers", (d) => d.count, "num"], ["Cancelled", (d) => d.cancelled, "num"], ["In use", (d) => d.live, "num"]], g.documents, { empty: "None this month." }), { note: "Table 13" })}`);
  bindMonth(view);
  view.actions = {
    file: async () => {
      save(`GSTR-1 to check ${gstMonth.value}.json`, JSON.stringify(await view.get(`/gstr1/${gstMonth.value}/file`)), "application/json");
      view.toast("Saved. Your accountant should check it before uploading it.");
    },
  };
}

export async function gstr3bTab(view) {
  const [g, listed] = await Promise.all([view.get(`/gstr3b/${gstMonth.value}`), view.get(`/gstr2b/${gstMonth.value}`)]);
  const sum = (x) => HEADS.reduce((s, [h]) => s + x[h], 0);
  const brought = sum(g.brought);
  const held = g.held.reduce((s, r) => s + r.amount, 0);
  view.show(html`${monthBar()}
    ${figures([["GST on sales", rupees(sum(g.outward))], ["GST on purchases", rupees(sum(g.credit))], ["Credit from earlier months", rupees(brought), g.brought_saved ? "" : "Not entered yet"], g.cash_total > 0 ? ["To pay in cash", rupees(g.cash_total)] : ["Credit left over", rupees(g.left_total)]])}
    <div class="grid-2">
      ${card("Sales", statement([["Taxable sales, less returns", g.outward.taxable], ...HEADS.map(([h, label]) => [label, g.outward[h]]), ["Total GST", sum(g.outward), "total"]]), { note: "Table 3.1 (a)", actions: agree(g.agrees.sales) })}
      ${card("Credit on purchases", table([["", (r) => r[0]], ...HEADS.map(([h, label]) => [label, (r) => money(r[1][h]), "num"])], [["From bills of this month", g.credit], sum(g.reverse) > 0 && ["GST you pay yourself", g.reverse], ["From earlier months", g.brought]].filter(Boolean)),
        { note: !listed.file ? "Table 4. Claim only what GSTR-2B also shows: add its file under GSTR-2B" : listed.month_waiting ? `Table 4. ${money(listed.month_waiting)} of this month's bills is not in GSTR-2B yet, so it can't be claimed yet` : "Table 4. All of this month's bills are in GSTR-2B", actions: html`${agree(g.agrees.purchases)}${can("finance.write") && button("Credit from earlier months", "credit")}` })}
    </div>
    ${g.reverse_bills.length > 0 && card("Purchases on which you pay the GST (reverse charge)", table([["Bill", (r) => html`${r.no}<span class="sub">Their no. ${r.their_no}</span>`], ["Date", (r) => date(r.date)], ["Supplier", (r) => r.supplier], ["Rate", (r) => `${r.rate}%`, "num"], ...taxes], g.reverse_bills),
      { note: `Tables 3.1 (d) and 4. ${money(sum(g.reverse))} has to be paid in cash, and the same amount is in the credit above`, actions: agree(g.agrees.reverse) })}
    ${card("What to pay", table([["", ([, label]) => label], ["GST on sales", ([h]) => money(g.outward[h]), "num"], ["Paid with credit", ([h]) => money(g.uses.filter((u) => u.against === h).reduce((s, u) => s + u.amount, 0)), "num"], sum(g.reverse) > 0 && ["Reverse charge", ([h]) => money(g.reverse[h]), "num"], ["To pay in cash", ([h]) => html`<b>${money(g.cash[h] + g.reverse[h])}</b>`, "num"], ["Credit left", ([h]) => money(g.left[h]), "num"]].filter(Boolean), HEADS),
      { note: "IGST credit is used first. CGST and SGST credit can't pay for one another" })}
    ${g.uses.length > 0 && card("How the credit is used", table([["Credit", (u) => name[u.credit]], ["Against", (u) => name[u.against]], ["Amount", (u) => money(u.amount), "num"]], g.uses))}
    ${g.held.length > 0 && card("GST on purchases that is left out", table([["Entry", (r) => r.no], ["Date", (r) => date(r.date)], ["Why", (r) => r.what], ["GST", (r) => money(r.amount), "num"]], g.held), { note: `${money(held)} is in your books but not in the credit above. It can be claimed only with a tax invoice from a supplier with a GSTIN` })}
    <div class="grid-2">
      ${card("Sales to consumers in other states", table([["Place of supply", (r) => r.place], ["Taxable", (r) => money(r.taxable), "num"], ["IGST", (r) => money(r.igst), "num"]], g.consumers, "None this month."), { note: "Table 3.2, included in the sales above" })}
      ${card("Sales at 0%", statement([["Nil-rated and exempt sales", g.nil]]), { note: "Table 3.1 (c)" })}
    </div>
    <p class="muted small">Working figures for your accountant. Nothing is filed or paid from here. Reverse charge is counted in the month of the bill, and only on bills where you entered it: ask your accountant which purchases need it. Not included: credit that must be given back, interest and late fees, exports and the composition scheme.</p>`);
  bindMonth(view);
  view.actions = {
    credit: () => openForm({
      title: "Credit from earlier months", note: "Copy the credit balance at the start of this month from the electronic credit ledger on the GST portal.", values: g.brought,
      fields: HEADS.map(([h, label]) => ({ name: h, label: `${label} ₹`, type: "number" })),
      onSubmit: (d) => view.post(`/gstr3b/${gstMonth.value}/credit`, d).then(view.reload),
    }),
  };
}
