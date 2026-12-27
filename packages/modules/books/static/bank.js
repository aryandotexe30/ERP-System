import { amount, badge, button, can, card, date, empty, facts, figures, html, money, openEntry, openForm, rupees, statement, table, today } from "./kit.js";

const write = () => can("finance.write");
const base64 = (file) => new Promise((done, fail) => {
  const reader = new FileReader();
  reader.onload = () => done(reader.result.split(",")[1] || "");
  reader.onerror = () => fail(new Error("Couldn't read the file."));
  reader.readAsDataURL(file);
});

export async function bankTab(view) {
  const { accounts } = await view.get("/banks");
  view.show(card("Bank accounts", table([
    ["Account", (a) => html`${button(a.name, "open", { id: a.id })}<span class="sub">${[a.bank, a.account_no && `ending ${a.account_no.slice(-4)}`].filter(Boolean).join(", ")}</span>`],
    ["Balance in your books", (a) => money(a.balance), "num"], ["Statement up to", (a) => (a.last ? date(a.last) : "None yet")], ["To match", (a) => (a.to_match ? badge("partial", `${a.to_match} lines`) : a.last ? badge("matched", "All matched") : "–")],
    ["", (a) => write() && button("Add statement", "statement", { id: a.id }), "do"],
  ], accounts, { empty: empty("Add your bank account, then bring in its statement to check it against your books.", write() && button("Add bank account", "add", {}, "primary"), "wallet") }),
    { note: "Download the statement from your bank's site as Excel or CSV and add it here. The app does not sign in to your bank", actions: write() && accounts.length > 0 && button("Add bank account", "add", {}, "primary") }));
  view.actions = {
    open: ({ id }) => view.go(accountScreen, { id }),
    statement: ({ id }) => statementForm(view, id),
    add: () => openForm({
      title: "Add a bank account", note: accounts.length ? "It starts at zero. Record a transfer or an opening entry for the money in it." : "This is the bank account your books already use.",
      fields: [{ name: "name", label: "Name", required: true, placeholder: "HDFC current account" }, { name: "bank_name", label: "Bank" }, { name: "account_no", label: "Account number", required: true }, { name: "ifsc", label: "IFSC code" }],
      onSubmit: (d) => view.post("/banks", d).then(view.reload),
    }),
  };
}

function statementForm(view, id) {
  openForm({
    title: "Add a bank statement", submit: "Read the statement", note: "Excel or CSV, with the date, the narration and the money in and out. Lines that are already here are skipped.",
    fields: [{ name: "file", label: "Statement file", type: "file", accept: ".csv,.xlsx,.txt", required: true }],
    onSubmit: async ({ file }) => {
      if (!file) throw new Error("Choose the statement file.");
      const r = await view.post(`/banks/${id}/statement`, { name: file.name, content: await base64(file) });
      view.toast(`${r.added} lines added, ${r.matched} matched by themselves${r.already_here ? `, ${r.already_here} were here already` : ""}`);
      if (r.gaps) view.toast("The running balance in this file jumps. Some lines may be missing.", "error");
      view.go(accountScreen, { id });
    },
  });
}

async function accountScreen(view, { id, on = today() }) {
  const r = await view.get(`/banks/${id}/reconciliation?on=${on}`);
  const reload = () => view.go(accountScreen, { id, on });
  const total = (rows) => rows.reduce((s, x) => s + x.amount, 0);
  const paid = r.not_at_bank.filter((e) => e.amount < 0);
  const received = r.not_at_bank.filter((e) => e.amount > 0);
  const moves = [["Money in", (x) => x.amount > 0 && amount(x.amount), "num"], ["Money out", (x) => x.amount < 0 && amount(-x.amount), "num"]];
  view.show(html`<div class="row between"><button type="button" class="btn sm" data-act="back">Back</button><div class="actions">${write() && r.started && button("Match again", "again")}${write() && button("Add statement", "statement", {}, "primary")}</div></div>
    <div class="card period"><div class="fields"><label>Balance as on<input type="date" name="on" value="${on}"></label></div></div>
    ${r.started ? html`
      ${figures([["In your books", rupees(r.book)], ["At the bank", r.bank === null ? "–" : rupees(r.bank), r.bank === null ? "No balance in the file" : date(r.bank_date)], ["Bank lines to match", r.not_in_books.length, "", r.not_in_books.length > 0], ["In your books only", r.not_at_bank.length]])}
      ${card("Why the two balances differ", html`${statement([
        ["Balance in your books", r.book], ["Add payments the bank has not shown yet", -total(paid)], ["Less receipts the bank has not shown yet", -total(received)], ["Bank lines that are not in your books", total(r.not_in_books)],
        Math.abs(r.opening_gap) > 0.004 && [`Difference from before ${date(r.started)}`, r.opening_gap], ["Balance the bank should show", r.expected, "total"], r.bank !== null && ["Balance on the statement", r.bank, "total"]])}
        ${Math.abs(r.opening_gap) > 0.004 && html`<p class="muted small mt-12">Your books and the bank already differed when the first statement began. Bring in older statements, or correct the opening balance.</p>`}`,
        { actions: r.agrees === null ? "" : r.agrees ? badge("matched", "Explained in full") : badge("variance", "Lines are missing from the statement") })}
      ${card("Bank lines to match", table([
        ["Date", (l) => date(l.date)], ["On the statement", (l) => html`${l.description}${l.reference && html`<span class="sub">${l.reference}</span>`}`], ...moves,
        ["", (l) => write() && html`${button("Match", "match", { line: l.id })}${button("Add to books", "record", { line: l.id })}`, "do"],
      ], r.not_in_books, { search: "Find a line", export: "Bank lines to match", empty: "Every bank line is matched." }), { note: "Match a line to what you recorded, or add what is missing, such as bank charges" })}
      ${card("In your books, not at the bank yet", table([["Date", (e) => date(e.date)], ["Entry", (e) => button(e.no, "entry", { id: e.journal_id })], ["What for", (e) => e.what], ...moves], r.not_at_bank, { search: "Find an entry", export: "Not at the bank yet", empty: "Everything you recorded has reached the bank." }), { note: "Cheques not cleared yet, or entries made by mistake" })}
      ${card("Matched", table([["Date", (l) => date(l.date)], ["On the statement", (l) => l.description], ["In your books", (l) => html`${l.no}<span class="sub">${l.what}</span>`], ...moves, ["", (l) => write() && button("Undo", "undo", { line: l.id }), "do"]], r.matched, { search: "Find a line", export: "Matched bank lines", empty: "None yet." }))}`
    : html`${card(r.account.name, facts([["Balance in your books", money(r.book)]]))}${empty("Add a statement to compare the bank with your books.", write() && button("Add statement", "statement"), "wallet")}`}`);
  view.root.querySelector('[name="on"]').onchange = (e) => e.target.value && view.go(accountScreen, { id, on: e.target.value });
  const line = (lineId) => r.not_in_books.find((l) => l.id === lineId);
  view.actions = {
    back: () => view.go(bankTab), statement: () => statementForm(view, id), entry: (e) => openEntry(view, e.id),
    again: async () => { const { matched } = await view.post(`/banks/${id}/match`); view.toast(matched ? `${matched} more matched` : "Nothing more could be matched for certain"); reload(); },
    undo: async (d) => { await view.post(`/bank-lines/${d.line}/unmatch`); reload(); },
    match: async (d) => {
      const { entries } = await view.get(`/bank-lines/${d.line}/choices`);
      if (!entries.length) return view.toast(`Nothing in your books for ${money(Math.abs(line(d.line).amount))} is waiting. Use Add to books.`);
      openForm({
        title: "Match this line", submit: "Match", note: `${line(d.line).description}, ${money(Math.abs(line(d.line).amount))} on ${date(line(d.line).date)}`,
        fields: [{ name: "entry_id", label: "In your books", type: "select", required: true, value: entries[0].id, wide: true, options: entries.map((e) => [e.id, `${date(e.date)}, ${e.no}, ${e.what}`]) }],
        onSubmit: (f) => view.post(`/bank-lines/${d.line}/match`, f).then(reload),
      });
    },
    record: async (d) => {
      const l = line(d.line);
      const inward = l.amount > 0;
      const [{ accounts }, docs] = await Promise.all([view.api("/api/v1/finance/accounts"), view.api(`/api/v1/finance/${inward ? "ar/invoices" : "ap/bills"}`)]);
      const open = (docs.invoices || docs.bills).filter((x) => x.balance_due >= Math.abs(l.amount) - 0.004 && !["credit_note", "proforma"].includes(x.invoice_type) && x.bill_type !== "debit_note" && x.status !== "cancelled");
      const kinds = accounts.filter((a) => !["1100", "2000", "1200", "1210", "1300", "2110", "2120", "2130", r.account.code].includes(a.code));
      openForm({
        title: "Add to your books", submit: "Add and match", note: `${l.description}, ${money(Math.abs(l.amount))} ${inward ? "came in" : "went out"} on ${date(l.date)}`,
        fields: [{ name: "against", label: inward ? "Payment for an invoice" : "Payment of a bill", type: "select", blank: inward ? "Not for an invoice" : "Not for a bill", wide: true, options: open.map((x) => [x.id, `${x.invoice_no || x.vendor_invoice_no || x.bill_no}, ${x.customer_name || x.vendor_name}, ${money(x.balance_due)} due`]) },
          { name: "account_code", label: "Or what it was for", type: "select", value: inward ? "4200" : "6400", options: kinds.map((a) => [a.code, a.name]) }, { name: "note", label: "Note", value: l.description }],
        onSubmit: (f) => view.post(`/bank-lines/${d.line}/record`, f).then(reload),
      });
    },
  };
}
