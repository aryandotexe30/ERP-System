import { badge, button, can, card, date, empty, figures, html, money, openForm, rupees, table } from "./kit.js";

const when = (b) => (b.days < 0 ? `${-b.days} ${b.days === -1 ? "day" : "days"} late` : b.days === 0 ? "Today" : `In ${b.days} ${b.days === 1 ? "day" : "days"}`);

export async function smallTab(view) {
  const s = await view.get("/small-suppliers");
  const write = can("finance.write");
  const ask = s.suppliers.filter((x) => x.ask).length;
  view.show(html`
    ${figures([["Past the last day", rupees(s.sums.late), "", s.sums.late > 0], ["To pay within 7 days", rupees(s.sums.soon)], ["To pay later", rupees(s.sums.open)], [`At risk by ${date(s.year_end)}`, rupees(s.sums.by_year_end), "If none of it is paid"]])}
    ${ask > 0 && card("Say what kind they are", html`<p>${badge("partial", `${ask} to check`)} ${ask === 1 ? "A supplier has" : "Some suppliers have"} a Udyam number, but it does not say whether they are micro, small, medium or a trader. Their Udyam certificate does. Choose it in the list below.</p>`)}
    ${card("Unpaid bills of micro and small suppliers", table([["Bill", (b) => html`<b>${b.no}</b>${b.their_no && html`<span class="sub">Their no. ${b.their_no}</span>`}`], ["Supplier", (b) => b.supplier], ["Delivered", (b) => date(b.delivered)], ["Pay by", (b) => html`<b>${date(b.pay_by)}</b>${b.due_date > b.pay_by && html`<span class="sub">Your own date is ${date(b.due_date)}</span>`}`], ["Still to pay", (b) => money(b.left), "num"], ["", (b) => badge({ late: "overdue", soon: "partial", open: "matched" }[b.state], when(b))]],
      s.bills, { search: "Find a bill or supplier", export: "Micro and small suppliers", empty: "No unpaid bills of micro or small suppliers." }), { note: "Pay these first", actions: html`<a class="btn sm" href="#/finance/bills">Pay under Accounts</a>` })}
    ${card("Your suppliers", table([["Supplier", (x) => html`<b>${x.name}</b><span class="sub">${x.udyam ? `Udyam ${x.udyam}` : "No Udyam number"}</span>`], ["Kind", (x) => (x.kind ? x.kind_name : x.ask ? badge("partial", "Not said yet") : "Not said yet")], ["Agreed in writing", (x) => (!["micro", "small"].includes(x.kind) ? "–" : x.agreed_days ? html`${x.agreed_days} days${x.agreed_days > 45 && html`<span class="sub">Counted as 45</span>`}` : "Nothing, so 15 days")], ["", (x) => write && button(x.kind ? "Change" : "Choose kind", "kind", { id: x.id }), "do"]],
      [...s.suppliers].sort((a, b) => b.ask - a.ask), { search: "Find a supplier", empty: empty("Add suppliers in Purchases first.") }))}
    <p class="muted small">Why this matters: the law asks you to pay micro and small suppliers within the time agreed in writing, 45 days at most, or within 15 days when nothing is agreed. What is paid later counts as a cost for income tax only in the year you pay it (section 37 of the Income-tax Act 2025, earlier 43B(h)). Traders and medium businesses are usually outside this rule. The days are counted from the goods receipt, or from the bill date when there is none. This is a reminder: check it with your accountant.</p>`);
  view.actions = {
    kind: ({ id }) => {
      const x = s.suppliers.find((r) => r.id === id);
      openForm({
        title: x.name, note: "The Udyam certificate shows whether it is micro, small or medium, and whether it makes things, gives services or trades.",
        fields: [{ name: "kind", label: "Kind of business", type: "select", required: true, value: x.kind, options: s.kinds }, { name: "agreed_days", label: "Days to pay, agreed in writing", type: "number", value: x.agreed_days || "", help: "Leave empty when nothing is agreed in writing" }],
        onSubmit: (d) => view.post(`/small-suppliers/${id}`, d).then(view.reload),
      });
    },
  };
}
