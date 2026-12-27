import { badge, barChart, bindPeriod, button, can, card, date, entryButton, figures, html, money, openEntry, openForm, periodBar, query, rupees, statement, table, today } from "./kit.js";

export async function expensesTab(view) {
  const x = await view.get(`/expenses${query()}`);
  view.show(html`${periodBar()}
    ${card("Where the money went", x.kinds.length ? html`${barChart(x.kinds.slice(0, 8).filter((k) => k.amount > 0).map((k) => ({ label: k.name, value: k.amount })))}<div class="mt-12">${statement([["All running costs", x.total, "total"]])}</div>` : html`<p class="muted">No expenses in this period.</p>`,
      { note: "Running costs, however they were entered. The cost of goods is not included", actions: can("finance.write") && button("Add expense", "add", {}, "primary") })}
    ${card("Expenses", table([["Date", (r) => date(r.date)], ["Entry", entryButton], ["What for", (r) => r.what], ["Kind", (r) => r.kind], ["Amount", (r) => money(r.amount), "num"]], x.rows, { search: "Find an expense", export: "Expenses", empty: "None in this period." }))}`);
  bindPeriod(view);
  view.actions = {
    entry: ({ id }) => openEntry(view, id),
    add: async () => {
      const [{ accounts }, banks] = await Promise.all([view.api("/api/v1/finance/accounts"), view.get("/banks")]);
      const names = Object.fromEntries(banks.accounts.map((b) => [b.code, b.name]));
      openForm({
        title: "Add an expense", submit: "Save expense", note: "For small things paid at once, such as tea, fuel or courier. For a GST bill or TDS, use Bill for an expense under Accounts.",
        fields: [{ name: "account_code", label: "Kind", type: "select", required: true, options: accounts.filter((a) => a.account_type === "expense").map((a) => [a.code, a.name]) }, { name: "amount", label: "Amount ₹", type: "number", required: true }, { name: "note", label: "What was it for?", required: true },
          { name: "date", label: "Date", type: "date", required: true, value: today() }, { name: "paid_from", label: "Paid from", type: "select", required: true, value: "1000", options: [["1000", "Cash"], ["1010", names[1010] || "Bank"], ...banks.accounts.filter((b) => b.code !== "1010").map((b) => [b.code, b.name])] }],
        onSubmit: (d) => view.post("/expenses", d).then(() => { view.toast("Expense saved"); return view.reload(); }),
      });
    },
  };
}

export async function closingTab(view) {
  const now = new Date();
  const from = now.getFullYear() - (now.getMonth() < 3 ? 1 : 0);
  const [c, ...years] = await Promise.all([view.get("/closing"), view.get(`/closing/year/${from}`), view.get(`/closing/year/${from - 1}`)]);
  const close = can("finance.close");
  const lastMonth = new Date(now.getFullYear(), now.getMonth(), 0).toLocaleDateString("en-CA");
  view.show(html`
    ${figures([["Books locked up to", c.locked_until ? date(c.locked_until) : "Not locked"], ["Checks", c.checks.every((x) => x.ok) ? "All agree" : "Look below", "", !c.checks.every((x) => x.ok)]])}
    ${card("Do the books agree?", table([["Check", (x) => html`${x.name}<span class="sub">${x.help}</span>`], ["In the ledger", (x) => money(x.ledger), "num"], ["In the records", (x) => money(x.records), "num"], ["", (x) => (x.ok ? badge("matched", "Agrees") : badge("variance", `Differs by ${money(Math.abs(x.ledger - x.records))}`))]], c.checks), { note: "Worked out afresh each time you open this page" })}
    ${card("Finish before you lock", table([["What", (w) => w.name], ["", (w) => (w.count === 0 ? badge("matched", "Nothing left") : badge("partial", w.amount === null ? `${w.count} left` : money(w.amount)))]], c.waiting))}
    <div class="grid-2">
      ${card("Lock the books", html`<p>After you give figures to your accountant or file a return, lock that period so nothing in it can change by mistake.</p>
        <p class="mt-12">${close ? html`${button("Lock a period", "lock", {}, "primary")} ${c.locked_until && button("Open again", "reopen")}` : "Your login can't lock the books."}</p>
        ${c.history.length > 0 && table([["When", (h) => date(h.at.slice(0, 10))], ["What", (h) => html`${h.what}${h.reason && html`<span class="sub">${h.reason}</span>`}`], ["Up to", (h) => (h.lock_until_date ? date(h.lock_until_date) : "Fully open")]], c.history)}`)}
      ${card("Years", html`${table([["Year", (y) => `${y.start.slice(0, 4)}-${y.end.slice(2, 4)}`], ["Profit", (y) => html`<span class="${y.profit < 0 && "late"}">${money(y.profit)}</span>`, "num"], ["", (y) => (c.locked_until >= y.end ? badge("matched", "Closed") : y.over ? close && button("Close the year", "lock", { until: y.end }) : "Running"), "do"]], years)}
        <p class="muted small mt-12">Closing a year locks it. Its profit moves into the owner's capital on the balance sheet by itself. Enter depreciation, income tax and your accountant's corrections first.</p>`)}
    </div>
    ${card("Starting from other books", html`<p>Enter the balances from your earlier books, such as Tally: bank, cash, loans, machines, taxes to pay. The difference becomes the owner's capital.</p><p class="mt-12">${can("finance.write") && button("Enter opening balances", "opening")} <a class="btn sm" href="#/module/reports/import">Bring in stock and unpaid invoices</a></p>`)}`);
  view.actions = {
    lock: ({ until }) => openForm({ title: until ? "Close the year" : "Lock a period", submit: "Lock", note: "Nothing dated on or before this day can be added after this.", fields: [{ name: "until", label: "Lock up to", type: "date", required: true, value: until || lastMonth }, { name: "note", label: "Note", placeholder: "GST filed" }], onSubmit: (d) => view.post("/closing/lock", d).then(view.reload) }),
    reopen: () => openForm({ title: "Open the books again", submit: "Open", tone: "danger", note: "Figures you gave to your accountant or filed may no longer match. The reason is kept.", fields: [{ name: "until", label: "Keep locked up to", type: "date", help: "Leave empty to open everything" }, { name: "reason", label: "Why?", required: true, wide: true }], onSubmit: (d) => view.post("/closing/reopen", d).then(view.reload) }),
    opening: async () => {
      const { accounts } = await view.api("/api/v1/finance/accounts");
      const skip = ["1100", "1200", "1210", "2000", "2010"];
      const sum = (lines, side) => lines.reduce((s, l) => s + Number(l[side] || 0), 0);
      openForm({
        title: "Opening balances", submit: "Save balances", note: "What you own is a debit, what you owe is a credit. Leave out customers, suppliers and stock: they come in from Excel.",
        fields: [{ name: "date", label: "As on", type: "date", required: true, value: `${from}-03-31`, help: "The day before you start here" },
          { name: "lines", label: "Balances", initial: [{}, {}, {}], rows: [{ name: "account_code", label: "Account", type: "select", lead: true, options: accounts.filter((a) => !skip.includes(a.code)).map((a) => [a.code, a.name]) }, { name: "debit", label: "Debit ₹", type: "number" }, { name: "credit", label: "Credit ₹", type: "number" }] }],
        live: (d) => { const gap = sum(d.lines, "debit") - sum(d.lines, "credit"); return html`Owner's capital: <b>${money(Math.abs(gap))}</b>${gap < -0.004 && " more owed than owned"}`; },
        onSubmit: (d) => view.post("/opening", { ...d, lines: d.lines.filter((l) => l.debit || l.credit) }).then(() => { view.toast("Opening balances saved"); return view.reload(); }),
      });
    },
  };
}
