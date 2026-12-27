import { amount, badge, bindPeriod, button, card, date, drcr, entryButton, figures, html, lastDay, money, openEntry, periodBar, printLink, query, rupees, sentence, statement, table } from "./kit.js";

const SHORT = { 2010: "Goods received, not billed" };
const ledgerLink = (r) => (r.code ? button(SHORT[r.code] || r.name, "ledger", { code: r.code }, "ghost") : r.name);
const openLedger = (view) => ({ ledger: ({ code }) => view.go(ledgerScreen, code), entry: ({ id }) => openEntry(view, id) });
const sidesBadge = (ok, yes, no) => (ok ? badge("matched", yes) : badge("variance", no));

export async function balanceSheetTab(view) {
  const b = await view.get(`/balance-sheet?on=${lastDay()}`);
  const t = b.totals;
  const rows = (group) => b.groups[group].map((r) => [ledgerLink(r), r.amount]);
  const part = (title, group) => b.groups[group].length > 0 && [...rows(group), [title, t[group], "total"]];
  view.show(html`${periodBar()}
    ${figures([["What the business owns", rupees(b.assets)], ["What it owes others", rupees(t.loans + t.payable)], ["Owner's money and profit", rupees(t.capital)], [b.profit_this_year < 0 ? "Loss this year" : "Profit this year", rupees(Math.abs(b.profit_this_year)), `Since ${date(b.year_start)}`, b.profit_this_year < 0]])}
    <div class="grid-2">
      ${card("What the business owns", statement([...(part("Fixed assets", "fixed") || []), ...(part("Current assets", "current") || []), ["Total assets", b.assets, "total"]]), { note: `As on ${date(b.on)}` })}
      ${card("What it owes, and the owner's money", statement([...(part("Loans", "loans") || []), ...(part("To suppliers, staff and government", "payable") || []), ...(part("Capital and profit", "capital") || []), ["Total liabilities and capital", b.liabilities_and_capital, "total"]]),
        { actions: sidesBadge(b.balanced, "Both sides match", "The two sides differ") })}
    </div>
    <p class="muted small">Click an account to see what is in it. Profit of earlier years is carried forward by itself. Provisions such as income tax, and any stock adjustment at the year end, are for your accountant to enter.</p>`);
  bindPeriod(view);
  view.actions = openLedger(view);
}

export async function cashFlowTab(view) {
  const c = await view.get(`/cash-flow${query()}`);
  const part = (title, p) => card(title, p.rows.length ? statement([...p.rows.map((r) => [r.name, r.amount]), ["Together", p.total, "total"]]) : html`<p class="muted">Nothing in this period.</p>`);
  view.show(html`${periodBar()}
    ${figures([["Cash and bank at the start", rupees(c.opening)], [c.net < 0 ? "Went down by" : "Went up by", rupees(Math.abs(c.net)), "", c.net < 0], ["Cash and bank at the end", rupees(c.closing)]])}
    ${part("From running the business", c.parts.operating)}
    <div class="grid-2">${part("Machines and other assets", c.parts.investing)}${part("Owner's money and loans", c.parts.financing)}</div>
    ${card("Check", statement([["Cash and bank at the start", c.opening], ["Change in the period", c.net], ["Cash and bank at the end", c.closing, "total"]]), { actions: sidesBadge(c.agrees, "Agrees with the cash and bank accounts", "Differs from the cash and bank accounts") })}`);
  bindPeriod(view);
}

export async function trialBalanceTab(view) {
  const t = await view.get(`/trial-balance${query()}`);
  const s = t.totals;
  view.show(html`${periodBar()}
    ${card("Trial balance", html`${table([
      ["Account", (a) => html`${ledgerLink(a)}<span class="sub">${a.code}, ${sentence(a.type === "cogs" ? "cost of goods" : a.type)}</span>`], ["Opening", (a) => drcr(a.opening), "num"], ["Debit", (a) => amount(a.debit), "num"], ["Credit", (a) => amount(a.credit), "num"], ["Closing", (a) => html`<b>${drcr(a.closing)}</b>`, "num"],
    ], t.accounts, { search: "Find an account", export: "Trial balance", empty: "Nothing has been recorded yet." })}
      <div class="mt-12">${statement([["Debits in the period", s.debit], ["Credits in the period", s.credit], ["Closing debit balances", s.closing_debit, "total"], ["Closing credit balances", s.closing_credit, "total"]])}</div>`,
      { note: "Click an account to see its ledger", actions: sidesBadge(t.balanced, "Debits equal credits", "Debits and credits differ") })}`);
  bindPeriod(view);
  view.actions = openLedger(view);
}

async function ledgerScreen(view, code) {
  const l = await view.get(`/ledger/${code}${query()}`);
  const all = (side) => l.entries.reduce((s, e) => s + e[side], 0);
  view.show(html`<div class="row between"><button type="button" class="btn sm" data-act="back">Back</button></div>${periodBar()}
    ${figures([["Opening balance", drcr(l.opening)], ["Debit", money(all("debit"))], ["Credit", money(all("credit"))], ["Closing balance", drcr(l.closing)]])}
    ${card(l.account.name, table([
      ["Date", (e) => date(e.date)], ["Entry", entryButton], ["What for", (e) => html`${e.what}<span class="sub">${e.source}</span>`], ["Debit", (e) => amount(e.debit), "num"], ["Credit", (e) => amount(e.credit), "num"], ["Balance", (e) => drcr(e.balance), "num"],
      ["", (e) => e.doc && printLink(e.doc, e.doc_id, "Open"), "do"],
    ], l.entries, { search: "Find an entry", export: `Ledger ${l.account.name}`, empty: "No entries in this period." }), { note: `Account ${l.account.code}` })}`);
  bindPeriod(view);
  view.actions = { ...openLedger(view), back: () => view.go(trialBalanceTab) };
}

export async function dayBookTab(view) {
  const d = await view.get(`/day-book${query()}`);
  view.show(html`${periodBar()}
    ${card("Day book", table([
      ["Date", (e) => date(e.date)], ["Entry", entryButton], ["What for", (e) => html`${e.what}<span class="sub">${e.source}</span>`], ["Debit", (e) => e.debits.join(", ")], ["Credit", (e) => e.credits.join(", ")], ["Amount", (e) => money(e.amount), "num"],
      ["", (e) => e.doc && printLink(e.doc, e.doc_id, "Open"), "do"],
    ], [...d.entries].reverse(), { search: "Find an entry", export: "Day book", empty: "Nothing was recorded in this period." }), { note: `${d.entries.length} entries, ${money(d.debit)} in all`, actions: sidesBadge(d.debit === d.credit, "Debits equal credits", "Debits and credits differ") })}`);
  bindPeriod(view);
  view.actions = openLedger(view);
}
