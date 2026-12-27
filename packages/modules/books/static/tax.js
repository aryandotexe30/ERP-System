import { badge, bindPeriod, button, can, card, date, figures, html, money, openForm, periodBar, query, rupees, statement, table, today } from "./kit.js";

const LIMITS = [{ name: "rate_person", label: "Individual or HUF, %", type: "number", required: true }, { name: "rate_other", label: "Firm or company, %", type: "number", required: true }, { name: "bill_limit", label: "Limit for one bill ₹", type: "number", help: "0 when there is none" }, { name: "period_limit", label: "Limit for the year or month ₹", type: "number" }];

export async function tdsTab(view) {
  const [t, { rates }] = await Promise.all([view.get(`/tds${query()}`), view.get("/tds/rates")]);
  const other = t.others.reduce((s, o) => s + o.amount, 0);
  const latest = rates.filter((r) => r.starts_on <= today());
  view.show(html`${periodBar()}
    ${figures([["Deducted from suppliers", rupees(t.deducted)], ["Deducted elsewhere", rupees(other), "Such as salaries"], ["Deposited", rupees(t.deposited)], ["Still to deposit", rupees(t.closing), "", t.closing > 0]])}
    <div class="grid-2">
      ${card("TDS to deposit", statement([["Not deposited at the start", t.opening], ["From suppliers' bills", t.deducted], ...t.others.map((o) => [o.name, o.amount]), ["Less deposited", -t.deposited], ["Still to deposit", t.closing, "total"]]),
        { note: "Usually due by the 7th of the next month, and 30 April for March", actions: html`${t.agrees ? badge("matched", "Agrees with the ledger") : badge("variance", "Differs from the ledger")}<a class="btn sm" href="#/finance/gst?do=paid">Record a deposit</a>` })}
      ${card("TDS your customers kept back", html`${statement([["In this period", t.customers_total], ["In all, to claim", t.customers_balance, "total"]])}<p class="muted small mt-12">Enter it when you record their payment under Accounts. Compare it with Form 26AS before you claim it.</p>`)}
    </div>
    ${card("Deducted from suppliers", table([
      ["Bill", (r) => html`<b>${r.no}</b>${r.their_no && html`<span class="sub">Their no. ${r.their_no}</span>`}`], ["Date", (r) => date(r.date)], ["Supplier", (r) => html`${r.supplier}<span class="sub">${r.pan ? `PAN ${r.pan}` : html`<span class="late">PAN not known</span>`}</span>`], ["For", (r) => (r.kind ? html`${r.kind}<span class="sub">${r.old_section} before April 2026</span>` : "Not said")],
      ["Before GST", (r) => money(r.base), "num"], ["Rate", (r) => `${r.rate}%`, "num"], ["TDS", (r) => money(r.tds), "num"], ["Deposit by", (r) => date(r.due)],
    ], t.bills, { search: "Find a supplier", export: "TDS register", empty: "No TDS was deducted in this period. Choose what it is for when you enter a bill for an expense." }), { note: "For the quarterly TDS return" })}
    ${t.customers.length > 0 && card("Kept back by customers", table([["Date", (r) => date(r.date)], ["Customer", (r) => r.customer], ["Invoice", (r) => r.invoice], ["Entry", (r) => r.no], ["TDS", (r) => money(r.amount), "num"]], t.customers, { export: "TDS by customers" }))}
    ${card("Rates and limits", table([
      ["Payment", (r) => html`${r.name}<span class="sub">${r.old_section} before April 2026</span>`], ["From", (r) => date(r.starts_on)], ["Individual or HUF", (r) => `${r.rate_person}%`, "num"], ["Firm or company", (r) => `${r.rate_other}%`, "num"],
      ["One bill above", (r) => (r.bill_limit ? rupees(r.bill_limit) : "–"), "num"], ["Total above", (r) => `${rupees(r.period_limit)} a ${r.per}`, "num"], ["", (r) => can("finance.write") && latest.includes(r) && button("New rate", "rate", { kind: r.kind }), "do"],
    ], rates), { note: "From section 393(1) of the Income-tax Act 2025. A new rate starts on its own day and leaves earlier bills alone" })}
    <p class="muted small">Ask your accountant whether you have to deduct TDS at all, and which payment code goes on the challan. Purchase of goods above ₹50 lakh, interest, salaries and payments abroad are not worked out here.</p>`);
  bindPeriod(view);
  view.actions = {
    rate: ({ kind }) => {
      const r = latest.filter((x) => x.kind === kind).pop();
      openForm({ title: `New rate: ${r.name}`, values: r, fields: [{ name: "starts_on", label: "From", type: "date", required: true }, ...LIMITS], onSubmit: (d) => view.post("/tds/rates", { ...d, kind }).then(view.reload) });
    },
  };
}
