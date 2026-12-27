import { whatsApp } from "/js/india.js";
import { bindPeriod, button, card, date, figures, html, icon, lastDay, money, openSheet, periodBar, printLink, query, rupees, state, table } from "./kit.js";

let side = "customer";

export async function accountsTab(view) {
  // Other screens link here with ?side=vendor, or with ?side=customer&id=… for one statement.
  if (view.query.side) side = view.query.side;
  if (view.query.id) return view.go(statementScreen, view.query.id);
  const { accounts } = await view.get(`/balances/${side}`);
  const theirs = side === "customer";
  const [label, owe, ahead] = theirs ? ["Customer", "Owes you", "Has paid ahead"] : ["Supplier", "You owe", "You have paid ahead"];
  const open = accounts.filter((a) => a.balance > 0);
  view.show(html`<div class="chips">${button("Customers", "side", { to: "customer" }, theirs && "primary")}${button("Suppliers", "side", { to: "vendor" }, !theirs && "primary")}</div>
    ${figures([[theirs ? "Customers owe you" : "You owe suppliers", rupees(open.reduce((s, a) => s + a.balance, 0)), `${open.length} ${open.length === 1 ? "account" : "accounts"}`]])}
    ${card(`${label} accounts`, table([
      [label, (a) => html`${button(a.name, "open", { id: a.id })}`], ["Code", (a) => a.code], ["Phone", (a) => a.phone || "–"],
      [owe, (a) => (a.balance > 0 ? html`<b>${money(a.balance)}</b>` : "–"), "num"], [ahead, (a) => (a.balance < 0 ? money(-a.balance) : "–"), "num"],
    ], accounts, { search: `Find a ${label.toLowerCase()}`, export: `${label} balances`, empty: `No ${label.toLowerCase()}s yet.` }), { note: "Open one to see, print or send its statement" })}`);
  view.actions = { side: ({ to }) => { side = to; view.reload(); }, open: ({ id }) => view.go(statementScreen, id) };
}

async function statementScreen(view, id) {
  const s = await view.get(`/statement/${side}/${encodeURIComponent(id)}${query()}`);
  const theirs = side === "customer";
  const [added, settled] = theirs ? ["Billed", "Received"] : ["Their bills", "Paid"];
  const company = state.bootstrap.company;
  const closing = s.closing < 0 ? `${money(-s.closing)} paid ahead` : money(s.closing);
  const send = theirs && s.closing > 0 && whatsApp(s.party.phone, `Hello, this is ${company.name}. As on ${date(lastDay())}, ${rupees(s.closing)} is due on your account with us. Please let us know if this does not match your books. Thank you.`);
  view.show(html`${periodBar()}
    ${card(s.party.name, html`${figures([[`Balance on ${date(s.start)}`, money(s.opening)], [added, money(s.entries.reduce((t, e) => t + e.added, 0))], [settled, money(s.entries.reduce((t, e) => t + e.settled, 0))], [theirs ? "Owes you" : "You owe", closing]])}
      ${table([
        ["Date", (e) => date(e.date)], ["Number", (e) => (e.doc ? printLink(e.doc, e.id, e.no, "") : e.no)], ["What", (e) => e.what],
        [added, (e) => (e.added ? money(e.added) : ""), "num"], [settled, (e) => (e.settled ? money(e.settled) : ""), "num"], ["Balance", (e) => html`<b>${money(e.balance)}</b>`, "num"],
      ], s.entries, { export: `Statement ${s.party.name}`, empty: "Nothing happened in this period." })}`,
      { note: [s.party.code, s.party.gstin].filter(Boolean).join(" · "), actions: html`${button("All accounts", "back")}${send && html`<a class="btn sm" href="${send}" target="_blank" rel="noopener">${icon("chat")}WhatsApp</a>`}${button("Print", "print", {}, "primary")}` })}`);
  bindPeriod(view);
  view.actions = {
    back: () => view.go(accountsTab),
    print: () => openSheet(html`<header><h2>${company.legal_name || company.name}</h2><div>Statement of account</div></header>
      <p class="mt-12"><b>${s.party.name}</b>${s.party.gstin && html`<br>GSTIN ${s.party.gstin}`}<br>${date(s.start)} to ${date(lastDay())}</p>
      <table class="mt-12"><thead><tr><th>Date</th><th>Number</th><th>What</th><th class="num">${added}</th><th class="num">${settled}</th><th class="num">Balance</th></tr></thead><tbody>
        <tr><td>${date(s.start)}</td><td></td><td>Balance before</td><td></td><td></td><td class="num">${money(s.opening)}</td></tr>
        ${s.entries.map((e) => html`<tr><td>${date(e.date)}</td><td>${e.no}</td><td>${e.what}</td><td class="num">${e.added ? money(e.added) : ""}</td><td class="num">${e.settled ? money(e.settled) : ""}</td><td class="num">${money(e.balance)}</td></tr>`)}
        <tr><td colspan="5"><b>${theirs ? "Due to us" : "Due to you"} on ${date(lastDay())}</b></td><td class="num"><b>${closing}</b></td></tr></tbody></table>`),
  };
}
