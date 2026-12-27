import { badge, barChart, bindPeriod, button, can, card, confirmAction, date, entryButton, figures, html, money, openEntry, openForm, periodBar, query, rupees, statement, table, today } from "./kit.js";

export async function expensesTab(view) {
  const [x, regular] = await Promise.all([view.get(`/expenses${query()}`), view.get("/regular")]);
  const write = can("finance.write");
  view.show(html`
    ${regular.due.length > 0 && card("Due now", table([["What", (r) => html`<b>${r.name}</b><span class="sub">${r.debit}, from ${r.credit}</span>`], ["Due", (r) => date(r.on)], ["Amount", (r) => money(r.amount), "num"], ["", (r) => write && html`${button("Enter", "enter", { id: r.id, on: r.on })} ${button("Skip", "skip", { id: r.id, on: r.on })}`, "do"]], regular.due),
      { note: "Regular entries that are not in the books yet", actions: write && regular.due.length > 1 && button("Enter all", "all", {}, "primary") })}
    ${periodBar()}
    ${card("Where the money went", x.kinds.length ? html`${barChart(x.kinds.slice(0, 8).filter((k) => k.amount > 0).map((k) => ({ label: k.name, value: k.amount })))}<div class="mt-12">${statement([["All running costs", x.total, "total"]])}</div>` : html`<p class="muted">No expenses in this period.</p>`,
      { note: "Running costs, however they were entered. The cost of goods is not included", actions: can("finance.write") && button("Add expense", "add", {}, "primary") })}
    ${card("Regular entries", table([["What", (r) => html`<b>${r.name}</b><span class="sub">${r.debit}, from ${r.credit}</span>`], ["How often", (r) => html`${r.every}${r.ends_on && html`<span class="sub">Until ${date(r.ends_on)}</span>`}`], ["Next", (r) => (r.next ? date(r.next) : "Finished")], ["Amount", (r) => money(r.amount), "num"], ["", (r) => write && button("Stop", "stop", { id: r.id }), "do"]],
      regular.entries, { empty: "None yet. Add rent, a loan instalment or insurance once, and enter it here with one click when it is due." }), { note: "Nothing is entered by itself: each one waits here for you when it is due", actions: write && button("Add regular entry", "regular") })}
    ${card("Expenses", table([["Date", (r) => date(r.date)], ["Entry", entryButton], ["What for", (r) => r.what], ["Kind", (r) => r.kind], ["Amount", (r) => money(r.amount), "num"]], x.rows, { search: "Find an expense", export: "Expenses", empty: "None in this period." }))}`);
  bindPeriod(view);
  const step = (path, body, text) => view.post(path, body).then(() => { view.toast(text); return view.reload(); });
  view.actions = {
    all: () => confirmAction("Enter everything that is due?", `${regular.due.length} entries, ${money(regular.due.reduce((s, r) => s + r.amount, 0))} in all. Each gets its own due date.`, "Enter all", () => step("/regular/enter-all", {}, "Entered")),
    skip: ({ id, on }) => confirmAction("Skip this one?", "It won't be asked again for this date.", "Skip", () => step(`/regular/${id}/enter`, { on, skip: true }, "Skipped")),
    stop: ({ id }) => confirmAction("Stop this entry?", "What is in the books stays. It won't come back.", "Stop", () => step(`/regular/${id}/stop`, {}, "Stopped")),
    enter: ({ id, on }) => {
      const r = regular.due.find((x) => x.id === id && x.on === on);
      openForm({ title: r.name, submit: "Enter it", note: `Due ${date(on)}. Change the amount if it differs this time.`, fields: [{ name: "amount", label: "Amount ₹", type: "number", required: true, value: r.amount }], onSubmit: (d) => step(`/regular/${id}/enter`, { on, ...d }, "Entered") });
    },
    regular: async () => {
      const [{ accounts }, { centres }] = await Promise.all([view.api("/api/v1/finance/accounts"), view.get(`/cost-centres${query()}`)]);
      const options = accounts.filter((a) => !["1100", "1200", "1210", "2000", "2010"].includes(a.code)).map((a) => [a.code, a.name]);
      openForm({
        title: "Add a regular entry", submit: "Save", note: "For things that come back with the same amount. For a supplier's bill with GST or TDS, use Bill for an expense under Accounts.",
        fields: [{ name: "name", label: "What is it?", required: true, placeholder: "Office rent" }, { name: "amount", label: "Amount ₹", type: "number", required: true }, { name: "every", label: "How often", type: "select", required: true, value: "1", options: [["1", "Every month"], ["3", "Every 3 months"], ["6", "Every 6 months"], ["12", "Every year"]] },
          { name: "debit_code", label: "What it is for (debit)", type: "select", required: true, options, help: "Such as rent, or a loan account" }, { name: "credit_code", label: "Paid from (credit)", type: "select", required: true, value: "1010", options }, centres.length > 0 && { name: "cost_center_id", label: "Cost centre", type: "select", options: centres.map((c) => [c.id, c.name]) },
          { name: "first_on", label: "First due on", type: "date", required: true, value: today() }, { name: "ends_on", label: "Last one by", type: "date", help: "Leave empty if it goes on" }].filter(Boolean),
        onSubmit: (d) => step("/regular", d, "Saved"),
      });
    },
    entry: ({ id }) => openEntry(view, id),
    add: async () => {
      const [{ accounts }, banks, { centres }] = await Promise.all([view.api("/api/v1/finance/accounts"), view.get("/banks"), view.get(`/cost-centres${query()}`)]);
      const names = Object.fromEntries(banks.accounts.map((b) => [b.code, b.name]));
      openForm({
        title: "Add an expense", submit: "Save expense", note: "For small things paid at once, such as tea, fuel or courier. For a GST bill or TDS, use Bill for an expense under Accounts.",
        fields: [{ name: "account_code", label: "Kind", type: "select", required: true, options: accounts.filter((a) => a.account_type === "expense").map((a) => [a.code, a.name]) }, { name: "amount", label: "Amount ₹", type: "number", required: true }, { name: "note", label: "What was it for?", required: true },
          { name: "date", label: "Date", type: "date", required: true, value: today() }, { name: "paid_from", label: "Paid from", type: "select", required: true, value: "1000", options: [["1000", "Cash"], ["1010", names[1010] || "Bank"], ...banks.accounts.filter((b) => b.code !== "1010").map((b) => [b.code, b.name])] }, centres.length > 0 && { name: "cost_center_id", label: "Cost centre", type: "select", options: centres.map((c) => [c.id, c.name]) }].filter(Boolean),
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
