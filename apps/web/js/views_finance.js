import { can, state } from "./api.js";
import { inUse, lineTotals } from "./order_lines.js";
import { badge, button, card, date, daysUntil, dueNote, figures, html, icon, money, openForm, openSheet, printLink, rupees, screens, sentence, statement, table, today, words } from "./ui.js";
import { GST_RATES, whatsApp } from "./india.js";

const MODES = [["bank_transfer", "Bank transfer"], ["upi", "UPI"], ["cash", "Cash"], ["cheque", "Cheque"], ["card", "Card"]];
const write = () => can("finance.write");
/** The Books module adds TDS, bank matching and the reports. */
const hasBooks = () => (state.bootstrap?.nav_items || []).some((n) => n.id === "books");
const BOOKS = "/api/v1/books";
/** Credit notes, and debit notes to suppliers, lower what is due. */
export const isCredit = (x) => x.invoice_type === "credit_note" || x.bill_type === "debit_note";
const isDue = (x) => x.balance_due > 0 && !isCredit(x) && !["paid", "cancelled", "draft"].includes(x.status);
const STATUS = { open: "Unpaid", partial: "Part paid", paid: "Paid" };
const payBadge = (x) => (isDue(x) && daysUntil(x.due_date) < 0 ? badge("overdue", "Late") : badge(x.status, STATUS[x.status]));
const dueCell = (x) => html`${date(x.due_date)}${isDue(x) && html`<span class="sub">${dueNote(x.due_date)}</span>`}`;

/** A WhatsApp message to a customer about an unpaid invoice. Opens WhatsApp for the user to send. */
export function remindLink(inv, customer, company) {
  const late = daysUntil(inv.due_date) < 0;
  return whatsApp(customer?.phone, late
    ? `Hello, this is a reminder from ${company.name}. Invoice ${inv.invoice_no} for ${rupees(inv.balance_due)} was due on ${date(inv.due_date)}. Please let us know when we can expect the payment. Thank you.`
    : `Hello from ${company.name}. Your invoice ${inv.invoice_no} is ready. ${rupees(inv.balance_due)} is due by ${date(inv.due_date)}. Thank you for your business.`);
}

async function paymentForm(view, { title, balance, fixed, submit }) {
  const received = fixed.direction === "inbound";
  const banks = hasBooks() ? (await view.api(`${BOOKS}/banks`).catch(() => ({ accounts: [] }))).accounts : [];
  const total = (d) => Number(d.amount || 0) + Number(d.tds || 0);
  openForm({
    title, submit, note: `${money(balance)} is still due.`,
    fields: [
      { name: "amount", label: "Amount ₹", type: "number", required: true, value: balance },
      { name: "payment_mode", label: "How", type: "select", required: true, value: "bank_transfer", options: MODES },
      { name: "payment_date", label: "Date", type: "date", required: true, value: today() },
      { name: "reference", label: "Reference", placeholder: "UTR or cheque number" },
      banks.length > 1 && { name: "account_code", label: received ? "Into" : "From", type: "select", blank: "Main account", options: [["1000", "Cash"], ...banks.map((b) => [b.code, b.name])] },
      received && hasBooks() && { name: "tds", label: "TDS they kept back ₹", type: "number", help: "Lower the amount above by the same" },
    ].filter(Boolean),
    live: (d) => { const left = balance - total(d); return left > 0.004 ? html`<span class="muted">Leaves ${money(left)} due</span>` : left < -0.004 ? html`<span class="late">${money(-left)} too much</span>` : html`<span class="muted">Settles it in full</span>`; },
    onSubmit: async (d) => {
      if (!(total(d) > 0)) throw new Error("Enter an amount above zero.");
      if (total(d) > balance + 0.004) throw new Error(`Only ${money(balance)} is due. Enter that or less.`);
      await view.api(Number(d.tds) > 0 ? `${BOOKS}/receipts` : "/api/v1/finance/payments", { method: "POST", body: JSON.stringify({ ...fixed, ...d }) });
      view.toast("Payment recorded");
      view.reload();
    },
  });
}
export const payInvoice = (view, inv) => paymentForm(view, {
  title: `Payment from ${inv.customer_name}`, submit: "Record payment", balance: inv.balance_due,
  fixed: { direction: "inbound", party_type: "customer", party_id: inv.customer_id, invoice_id: inv.id },
});
const payBill = (view, bill) => paymentForm(view, {
  title: `Pay ${bill.vendor_name}`, submit: "Record payment", balance: bill.balance_due,
  fixed: { direction: "outbound", party_type: "vendor", party_id: bill.vendor_id, bill_id: bill.id },
});

// ── Overview ────────────────────────────────────────────────────────────
async function overview(view) {
  const [s, { invoices }, { bills }, tb] = await Promise.all([view.get("/reports/statements"), view.get("/ar/invoices"), view.get("/ap/bills"), view.get("/reports/trial-balance")]);
  const pl = s.profit_and_loss;
  const bs = s.balance_sheet;
  const sum = (list) => list.reduce((t, x) => t + x.balance_due, 0);
  const netDue = (list) => sum(list.filter(isDue)) - sum(list.filter((x) => isCredit(x) && x.status !== "cancelled"));
  const owed = invoices.filter(isDue);
  const late = owed.filter((i) => daysUntil(i.due_date) < 0);
  const net = taxDue(tb).gst;
  view.show(html`
    ${figures([["Cash and bank", rupees(s.cash_position)], ["To collect", rupees(netDue(invoices)), late.length ? `${rupees(sum(late))} is late` : "Nothing late", late.length > 0], ["To pay", rupees(netDue(bills))],
      [net > 0 ? "GST to pay" : "GST credit", rupees(Math.abs(net))]])}
    <div class="grid-2">
      ${card("Profit and loss", html`${statement([["Sales", pl.revenue], ["Cost of goods sold", -pl.cogs], ["Gross profit", pl.gross_profit, "total"], ["Running costs", -pl.operating_expenses], [pl.net_profit < 0 ? "Net loss" : "Net profit", pl.net_profit, "total"]])}`, { note: "Everything recorded to date" })}
      ${card("Balance sheet", html`${statement([["What the business owns", bs.total_assets, "total"], ["What it owes others", bs.total_liabilities], ["Owner's money and profit", bs.total_equity_including_profit], ["Together", bs.total_liabilities + bs.total_equity_including_profit, "total"]])}
        <p class="mt-12">${bs.balanced ? badge("matched", "Both sides match") : badge("variance", "The two sides differ")}</p>`, { note: `As on ${date(today())}` })}
    </div>`);
}

/** Lines typed in by hand, for services and expenses that are not stock items. */
const freeLines = (price, extra = []) => ({ name: "lines", label: "For", rows: [
  { name: "description", label: "Description", required: true, lead: true }, ...extra,
  { name: "qty", label: "Quantity", type: "number", required: true, value: 1 }, { name: price, label: "Rate ₹", type: "number", required: true }, { name: "tax_rate", label: "GST", type: "select", required: true, value: "18", options: GST_RATES }] });
function checkLines(lines, price) {
  if (!lines.length || lines.some((l) => !(Number(l.qty) > 0) || !(Number(l[price]) > 0))) throw new Error("Add at least one line, with quantity and rate above zero.");
}

async function invoiceForm(view, invoices) {
  const { customers } = await view.api("/api/v1/sales/customers");
  if (!customers.length) throw new Error("Add a customer in Sales first.");
  openForm({
    title: "Invoice for a service", submit: "Create invoice", note: "For repairs, installation, rent and other work. To sell stock, make a sales order so that stock goes down too.",
    fields: [{ name: "customer_id", label: "Customer", type: "select", required: true, options: inUse(customers).map((c) => [c.id, c.name]) }, { name: "issue_date", label: "Invoice date", type: "date", required: true, value: today() }, { name: "due_date", label: "Payment due", type: "date", help: "30 days if left empty" },
      freeLines("unit_price", [{ name: "hsn_sac", label: "SAC code", placeholder: "9987" }])],
    live: (d) => html`<b>${money(lineTotals(d.lines, "unit_price").total)}</b> <span class="muted">with GST</span>`,
    onSubmit: async (d) => {
      checkLines(d.lines, "unit_price");
      const c = customers.find((x) => x.id === d.customer_id);
      const last = invoices.filter((i) => i.invoice_type === "tax_invoice" && i.status !== "cancelled").map((i) => i.issue_date).sort().pop();
      if (last && d.issue_date < last) throw new Error(`Your last invoice is dated ${date(last)}. Invoice numbers must run in date order, so use that date or later.`);
      const inv = await view.post("/ar/invoices", { ...d, customer_name: c.name, customer_gstin: c.gstin, place_of_supply: c.state_code, company_state: state.bootstrap.company.state_code });
      view.toast(`${inv.invoice_no} created`);
      view.reload();
    },
  });
}

async function billEntryForm(view) {
  const [{ vendors }, { accounts }] = await Promise.all([view.api("/api/v1/procurement/vendors"), view.get("/accounts")]);
  if (!vendors.length) throw new Error("Add a supplier in Purchases first.");
  const costs = accounts.filter((a) => a.account_type === "expense" || (hasBooks() && a.code === "1400"));
  const kinds = hasBooks() ? (await view.api(`${BOOKS}/tds/rates`)).rates : [];
  const centres = hasBooks() ? (await view.api(`${BOOKS}/cost-centres?start=${today()}&end=${today()}`)).centres : [];
  const names = [...new Map(kinds.map((r) => [r.kind, r.name]))];
  let why = "";
  let asked = "";
  /** Fill in the TDS rate the limits ask for. The user can change it. */
  const suggest = async (form) => {
    const value = (name) => form.querySelector(`[name="${name}"]`)?.value || "";
    const amount = [...form.querySelectorAll('[data-group="lines"] .line')].reduce((s, l) => s + Number(l.querySelector('[name="qty"]').value || 0) * Number(l.querySelector('[name="unit_cost"]').value || 0), 0);
    const ask = new URLSearchParams({ vendor_id: value("vendor_id"), kind: value("tds_kind"), amount: amount.toFixed(2), on: value("bill_date") }).toString();
    if (ask === asked) return;
    asked = ask;
    const ready = value("vendor_id") && value("tds_kind") && value("bill_date") && amount > 0;
    const got = ready ? await view.api(`${BOOKS}/tds/suggest?${ask}`).catch(() => null) : null;
    if (ask !== asked) return; // something else was typed while we waited
    why = got?.why || "";
    form.querySelector('[name="tds_rate"]').value = got?.rate || 0;
    form.dispatchEvent(new Event("input"));
  };
  openForm({
    title: "Bill for an expense", submit: "Save bill", note: "For rent, electricity, transport and services. For goods, enter the bill from the goods receipt in Purchases.",
    fields: [{ name: "vendor_id", label: "Supplier", type: "select", required: true, options: inUse(vendors).map((v) => [v.id, v.name]) }, { name: "vendor_invoice_no", label: "Their invoice number", required: true }, { name: "bill_date", label: "Bill date", type: "date", required: true, value: today() }, { name: "due_date", label: "Pay by", type: "date", help: "30 days if left empty" }, names.length > 0 && { name: "tds_kind", label: "TDS for", type: "select", blank: "No TDS", options: names }, { name: "tds_rate", label: "TDS to deduct, %", type: "number", value: 0, help: names.length > 0 && "Filled in from the limits. You can change it" },
      hasBooks() && { name: "reverse_rate", label: "GST you pay yourself, %", type: "number", value: 0, help: "Reverse charge, such as on goods transport, a lawyer or rent from an unregistered landlord. The bill then has no GST. Ask your accountant" },
      centres.length > 0 && { name: "cost_center_id", label: "Cost centre", type: "select", options: centres.map((c) => [c.id, c.name]) },
      freeLines("unit_cost", [{ name: "account_code", label: "Kind of cost", type: "select", required: true, options: costs.map((a) => [a.code, a.name]) }])].filter(Boolean),
    onChange: (name, scope) => name !== "tds_rate" && suggest(scope.closest("form")),
    live: (d) => html`<b>${money(lineTotals(d.lines, "unit_cost").total)}</b> <span class="muted">with GST, before TDS${d.tds_kind && why && `. ${why}`}</span>`,
    onSubmit: async (d) => {
      checkLines(d.lines, "unit_cost");
      const bill = await view.api(hasBooks() ? `${BOOKS}/bills` : "/api/v1/finance/ap/bills", { method: "POST", body: JSON.stringify({ ...d, vendor_name: vendors.find((v) => v.id === d.vendor_id).name }) });
      view.toast(`${bill.bill_no} saved`);
      view.reload();
    },
  });
}

/** Money left on a credit or debit note can go against something else that is unpaid. */
function creditForm(view, note, list) {
  const party = note.customer_name || note.vendor_name;
  const open = list.filter((x) => isDue(x) && (x.customer_id || x.vendor_id) === (note.customer_id || note.vendor_id));
  if (!open.length) return view.toast(`${party} has nothing unpaid to use this against. It stays on their account.`);
  openForm({
    title: `Use ${note.invoice_no || note.bill_no}`, submit: "Set off", note: `${money(note.balance_due)} is left on this note for ${party}.`,
    fields: [{ name: "target_id", label: "Against", type: "select", required: true, value: open[0].id, options: open.map((x) => [x.id, `${x.invoice_no || x.vendor_invoice_no || x.bill_no}, ${money(x.balance_due)} due`]) },
      { name: "amount", label: "Amount ₹", type: "number", help: "As much as fits, if left empty" }],
    onSubmit: async (d) => {
      const done = await view.post("/credits/use", { ...d, note_id: note.id });
      view.toast(`${money(done.amount)} set off`);
      view.reload();
    },
  });
}
const noteBadge = (x, label) => html`${badge("credit", label)}<span class="sub">${x.balance_due > 0 ? `${money(x.balance_due)} not used yet` : "Used"}</span>`;

// ── Invoices and bills ──────────────────────────────────────────────────
async function invoicesTab(view) {
  const [{ invoices }, buyers] = await Promise.all([view.get("/ar/invoices"), can("sales.read") ? view.api("/api/v1/sales/customers").catch(() => null) : null]);
  const customer = (inv) => buyers?.customers.find((c) => c.id === inv.customer_id);
  view.show(card("Invoices", table([
    ["Invoice", (i) => printLink("invoice", i.id, i.invoice_no, "")],
    ["Customer", (i) => html`${i.customer_name}${i.invoice_type !== "tax_invoice" && html`<span class="sub">${sentence(i.invoice_type)}</span>`}`],
    ["Date", (i) => date(i.issue_date)], ["Due", (i) => (i.invoice_type === "credit_note" ? "–" : dueCell(i))],
    ["Total", (i) => money(i.grand_total), "num"], ["Still due", (i) => (i.invoice_type === "credit_note" ? "–" : money(i.balance_due)), "num"],
    ["Status", (i) => (i.invoice_type === "credit_note" ? noteBadge(i, "Credit note") : payBadge(i))],
    ["", (i) => {
      if (isCredit(i)) return write() && i.balance_due > 0 && button("Use", "use", { id: i.id });
      const remind = isDue(i) && remindLink(i, customer(i), state.bootstrap.company);
      return html`${remind && html`<a class="btn sm" href="${remind}" target="_blank" rel="noopener">${icon("chat")}${daysUntil(i.due_date) < 0 ? "Remind" : "WhatsApp"}</a>`}${write() && isDue(i) && button("Record payment", "pay", { id: i.id })}`;
    }, "do"],
  ], invoices, { search: "Find an invoice or customer", export: "Invoices", empty: "No invoices yet. Delivering a sales order or billing at the counter creates one." }),
    { note: "Click an invoice number to print it or save it as a PDF", actions: write() && html`${can("sales.read") && button("Invoice for a service", "create")}${can("sales.write") && html`<a class="btn sm btn-primary" href="#/sales/orders?do=create">Sell stock</a>`}` }));
  view.actions = {
    pay: ({ id }) => payInvoice(view, invoices.find((i) => i.id === id)),
    use: ({ id }) => creditForm(view, invoices.find((i) => i.id === id), invoices),
    create: () => invoiceForm(view, invoices),
  };
}

const MATCH = { "3way_matched": ["matched", "Matches receipt"], "2way_matched": ["matched", "Matches order"], variance: ["variance", "Differs from order"], direct: ["direct", "Entered directly"] };
async function billsTab(view) {
  const { bills } = await view.get("/ap/bills");
  view.show(card("Bills from suppliers", table([
    ["Bill", (b) => html`${isCredit(b) ? printLink("debit_note", b.id, b.bill_no, "") : html`<b>${b.bill_no}</b>`}${b.vendor_invoice_no && html`<span class="sub">Their no. ${b.vendor_invoice_no}</span>`}`], ["Supplier", (b) => b.vendor_name],
    ["Due", (b) => (isCredit(b) ? "–" : dueCell(b))], ["Check", (b) => { if (isCredit(b)) return "–"; if (b.bill_type === "opening_balance") return "From before"; const [tone, label] = MATCH[b.match_status] || [b.match_status, b.match_status]; return badge(tone, label); }],
    ["Total", (b) => money(b.grand_total), "num"], ["Still due", (b) => (isCredit(b) ? "–" : money(b.balance_due)), "num"], ["Status", (b) => (isCredit(b) ? noteBadge(b, "Debit note") : payBadge(b))],
    ["", (b) => write() && b.balance_due > 0 && (isCredit(b) ? button("Use", "use", { id: b.id }) : isDue(b) && button("Pay", "pay", { id: b.id })), "do"],
  ], bills, { search: "Find a bill or supplier", export: "Bills", empty: "No bills yet. Enter one from a goods receipt in Purchases." }), { note: "What you owe, after TDS", actions: write() && can("procurement.read") && button("Bill for an expense", "create", {}, "primary") }));
  view.actions = { create: () => billEntryForm(view), use: ({ id }) => creditForm(view, bills.find((b) => b.id === id), bills), pay: ({ id }) => payBill(view, bills.find((b) => b.id === id)) };
}

async function paymentsTab(view) {
  const [{ payments }, { invoices }, { bills }] = await Promise.all([view.get("/payments"), view.get("/ar/invoices"), view.get("/ap/bills")]);
  const against = (p) => invoices.find((i) => i.id === p.invoice_id) || bills.find((b) => b.id === p.bill_id) || {};
  view.show(card("Payments", table([
    ["Payment", (p) => printLink("receipt", p.id, p.payment_no, "")], ["Date", (p) => date(p.payment_date)], ["Party", (p) => against(p).customer_name || against(p).vendor_name || words(p.party_type)],
    ["Against", (p) => against(p).invoice_no || against(p).bill_no || "On account"], ["How", (p) => html`${MODES.find(([m]) => m === p.payment_mode)?.[1] || (p.payment_mode === "tds" ? "TDS kept back" : "") || sentence(p.payment_mode)}${p.reference && html`<span class="sub">${p.reference}</span>`}`],
    ["Received", (p) => p.direction === "inbound" && money(p.amount), "num"], ["Paid out", (p) => p.direction === "outbound" && money(p.amount), "num"],
  ], payments, { search: "Find a payment", export: "Payments", empty: "No payments recorded yet." }), { note: "The latest 100. Click a number to print the receipt" }));
}

// ── GST ─────────────────────────────────────────────────────────────────
const HEADS = [["cgst", "2110", "CGST"], ["sgst", "2120", "SGST"], ["igst", "2130", "IGST"], ["reverse", "2140", "GST on reverse charge"], ["tds", "2200", "TDS"]];

/** What is still to be paid to the government, from the ledger, so payments already made count. Below zero is credit. */
export function taxDue(trialBalance) {
  const balance = (code) => trialBalance.accounts.find((a) => a.account_code === code)?.balance || 0;
  return { gst: balance("2100") + balance("2110") + balance("2120") + balance("2130") + balance("2140") - balance("1300"), reverse: balance("2140"), tds: balance("2200") };
}

function taxForm(view, due) {
  const total = (d) => [...HEADS.map(([id]) => id), "late"].reduce((s, id) => s + Number(d[id] || 0), 0);
  openForm({
    title: "Record GST or TDS paid", submit: "Record payment", note: "Copy the amounts from the challan. This records a payment you have already made; it does not pay the government.",
    fields: [...HEADS.map(([id, , label]) => ({ name: id, label: `${label} ₹`, type: "number" })), { name: "late", label: "Interest and late fee ₹", type: "number" },
      { name: "from", label: "Paid from", type: "select", required: true, value: "1010", options: [["1010", "Bank"], ["1000", "Cash"]] }, { name: "entry_date", label: "Date", type: "date", required: true, value: today() }, { name: "challan", label: "Challan number (CPIN or CIN)", required: true }],
    live: (d) => html`<b>${money(total(d))}</b> <span class="muted">paid. Due now: GST ${money(Math.max(0, due.gst))}, TDS ${money(due.tds)}</span>`,
    onSubmit: async (d) => {
      if (!(total(d) > 0)) throw new Error("Enter at least one amount.");
      const lines = [...HEADS.map(([id, code]) => [code, d[id]]), ["6400", d.late]].filter(([, amount]) => Number(amount) > 0).map(([account_code, amount]) => ({ account_code, debit: Number(amount), credit: 0 }));
      await view.post("/journals", { entry_date: d.entry_date, description: `Tax paid to the government, challan ${d.challan}`, ref_type: "tax_payment", lines: [...lines, { account_code: d.from, debit: 0, credit: Number(total(d).toFixed(2)) }] });
      view.toast("Tax payment recorded");
      view.reload();
    },
  });
}

async function gstTab(view) {
  const [g, tb] = await Promise.all([view.get("/reports/gst"), view.get("/reports/trial-balance")]);
  const out = g.gstr1_outward_supplies;
  const due = taxDue(tb);
  const net = due.gst;
  const paid = g.gstr3b_net_payable - net;
  view.show(html`
    ${figures([["GST on your sales", rupees(out.total_output_tax)], ["GST on your purchases", rupees(g.gstr2b_itc.eligible_itc)], [net > 0 ? "GST to pay" : "Credit to carry forward", rupees(Math.abs(net))], ["TDS to deposit", rupees(due.tds)]])}
    <div class="grid-2">
      ${card("GST on sales", statement([["Taxable sales", out.taxable_value], ["CGST", out.cgst], ["SGST", out.sgst], ["IGST", out.igst], ["Total GST collected", out.total_output_tax, "total"]]), { note: "For GSTR-1" })}
      ${card("What you pay", statement([["GST collected on sales", out.total_output_tax], ["Less credit on purchases", -g.gstr2b_itc.eligible_itc], Math.abs(paid) > 0.004 && ["Less paid already", -paid], [net > 0 ? "To pay" : "Credit to carry forward", Math.abs(net), "total"]]), { note: due.reverse > 0.004 ? `For GSTR-3B. ${money(due.reverse)} of reverse charge also has to be paid in cash, even when credit is left` : "For GSTR-3B", actions: write() && button("Record tax paid", "paid") })}
    </div>
    <section class="card row between"><p>These totals cover everything recorded so far. For one month, with the lists your accountant files from, open the monthly report.</p><a class="btn btn-primary" href="#/module/reports/gst">GST for a month</a></section>`);
  view.actions = { paid: () => taxForm(view, due) };
}

// ── Ledger ──────────────────────────────────────────────────────────────
async function ledgerTab(view) {
  const [{ journals }, tb] = await Promise.all([view.get("/journals"), view.get("/reports/trial-balance")]);
  view.show(html`
    ${card("Account balances", html`${table([
      ["Account", (a) => html`${a.account_name}<span class="sub">${a.account_code}</span>`], ["Type", (a) => sentence(a.account_type)],
      ["Debit", (a) => money(a.debit), "num"], ["Credit", (a) => money(a.credit), "num"], ["Balance", (a) => html`<b>${money(a.balance)}</b>`, "num"],
    ], tb.accounts, { search: "Find an account", export: "Trial balance" })}
      <div class="mt-12">${statement([["Total debits", tb.total_debit], ["Total credits", tb.total_credit, "total"]])}</div>`, { actions: tb.balanced ? badge("matched", "Debits equal credits") : badge("variance", "Debits and credits differ") })}
    ${card("Journal entries", table([
      ["Entry", (j) => button(j.journal_no, "open", { id: j.id })], ["Date", (j) => date(j.entry_date)], ["What for", (j) => j.description], ["Amount", (j) => money(j.total_debit), "num"],
    ], journals, { search: "Find an entry", export: "Journal entries", empty: "No entries yet. Sales, purchases and payments post here by themselves." }), { actions: write() && button("New entry", "create") })}`);
  view.actions = {
    open: ({ id }) => {
      const j = journals.find((x) => x.id === id);
      openSheet(html`<header><h2>${j.journal_no}</h2><div>${date(j.entry_date)}</div></header><p class="mt-12">${j.description}</p>
        <table class="mt-12"><thead><tr><th>Account</th><th class="num">Debit</th><th class="num">Credit</th></tr></thead><tbody>${(j.lines || []).map((l) =>
          html`<tr><td>${l.account_name} (${l.account_code})</td><td class="num">${Number(l.debit) ? money(l.debit) : ""}</td><td class="num">${Number(l.credit) ? money(l.credit) : ""}</td></tr>`)}</tbody></table>`);
    },
    create: async () => {
      const { accounts } = await view.get("/accounts");
      const total = (lines, side) => lines.reduce((s, l) => s + Number(l[side] || 0), 0);
      openForm({
        title: "New journal entry", submit: "Post entry", note: "For rent, salaries, drawings and corrections. Debits and credits must be equal.",
        fields: [
          { name: "description", label: "What is it for?", required: true, wide: true }, { name: "entry_date", label: "Date", type: "date", required: true, value: today() },
          { name: "lines", label: "Accounts", initial: [{}, {}], rows: [
            { name: "account_code", label: "Account", type: "select", required: true, lead: true, options: accounts.map((a) => [a.code, `${a.code} ${a.name}`]) },
            { name: "debit", label: "Debit ₹", type: "number" }, { name: "credit", label: "Credit ₹", type: "number" }] }],
        live: (d) => { const gap = total(d.lines, "debit") - total(d.lines, "credit"); return Math.abs(gap) < 0.005 ? html`<b>${money(total(d.lines, "debit"))}</b>` : html`<span class="late">${money(Math.abs(gap))} short on the ${gap > 0 ? "credit" : "debit"} side</span>`; },
        onSubmit: async (d) => {
          if (Math.abs(total(d.lines, "debit") - total(d.lines, "credit")) >= 0.005 || !total(d.lines, "debit")) throw new Error("Debits and credits must be equal and above zero.");
          await view.post("/journals", { ...d, lines: d.lines.map((l) => ({ account_code: l.account_code, debit: Number(l.debit || 0), credit: Number(l.credit || 0) })) });
          view.toast("Entry posted");
          view.reload();
        },
      });
    },
  };
}

export const renderFinance = screens({
  base: "/api/v1/finance",
  tabs: [["overview", "Overview", overview], ["invoices", "Invoices", invoicesTab], ["bills", "Bills", billsTab], ["payments", "Payments", paymentsTab], ["gst", "GST", gstTab], ["ledger", "Ledger", ledgerTab]],
});
