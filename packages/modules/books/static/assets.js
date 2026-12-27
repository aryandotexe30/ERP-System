import { badge, button, can, card, date, empty, figures, html, money, openForm, rupees, table, today } from "./kit.js";

const columns = (view, write) => [
  ["Asset", (a) => html`<b>${a.name}</b><span class="sub">${[a.code, a.kind, a.place].filter(Boolean).join(", ")}</span>`], ["Bought", (a) => date(a.bought)], ["Cost", (a) => money(a.cost), "num"],
  ["How", (a) => (a.method === "WDV" ? `${a.rate}% a year on what is left` : `Evenly over ${a.life} years`)], ["Depreciation so far", (a) => money(a.posted), "num"], ["Value in books", (a) => html`<b>${money(a.value)}</b>`, "num"], ["Not entered yet", (a) => (a.to_post ? money(a.to_post) : "–"), "num"],
  ["", (a) => write && button("Sold or scrapped", "sell", { id: a.id }), "do"],
];

export async function assetsTab(view) {
  const [r, banks] = await Promise.all([view.get(`/assets?on=${today()}`), view.get("/banks")]);
  const write = can("finance.write");
  const kept = r.assets.filter((a) => a.active);
  const gone = r.assets.filter((a) => !a.active);
  const money_in = [["1010", banks.accounts.find((b) => b.code === "1010")?.name || "Bank"], ["1000", "Cash"], ...banks.accounts.filter((b) => b.code !== "1010").map((b) => [b.code, b.name])];
  const s = r.schedule;
  view.show(html`
    ${figures([["What they cost", rupees(r.gross)], ["Depreciation so far", rupees(r.charged)], ["Value in your books", rupees(r.value)], ["Depreciation not entered yet", rupees(r.to_post), `Up to ${date(r.on)}`, r.to_post > 0]])}
    ${card("Machines, vehicles and other assets", table(columns(view, write), kept, { search: "Find an asset", export: "Assets", empty: empty("Add the machines, vehicles and computers you keep for years. Their cost is then spread over the years they are used.", write && button("Add asset", "add", {}, "primary"), "factory") }),
      { actions: html`${r.agrees ? badge("matched", "Agrees with the ledger") : badge("variance", "Differs from the ledger")}${write && kept.length > 0 && html`${button("Enter depreciation", "charge")}${button("Add asset", "add", {}, "primary")}`}` })}
    ${!r.agrees && card("Why it differs", html`<p>The ledger has assets of ${money(r.ledger_gross)} with ${money(r.ledger_charged)} of depreciation. This list has ${money(r.gross)} with ${money(r.charged)}. Usually an asset was entered on a supplier's bill or in the opening balances and still has to be added here.</p>`)}
    ${s.rows.length > 0 && card("Asset schedule for the year", table([["Kind", (x) => x.kind], ["Cost at start", (x) => rupees(x.cost_start), "num"], ["Bought", (x) => rupees(x.added), "num"], ["Sold", (x) => rupees(x.sold), "num"], ["Cost now", (x) => rupees(x.cost_end), "num"], ["Charged at start", (x) => rupees(x.charged_start), "num"], ["This year", (x) => rupees(x.charge), "num"], ["On sold ones", (x) => rupees(x.charged_sold), "num"], ["Value now", (x) => html`<b>${rupees(x.value_end)}</b>`, "num"]],
      s.rows.length > 1 ? [...s.rows, { kind: "Total", ...s.total }] : s.rows, { export: "Asset schedule" }), { note: `${date(s.start)} to ${date(s.end)}, for the balance sheet`, actions: s.agrees ? badge("matched", "Agrees with the ledger") : badge("variance", "Differs from the ledger") })}
    ${gone.length > 0 && card("No longer yours", table([["Asset", (a) => html`${a.name}<span class="sub">${a.code}</span>`], ["Cost", (a) => money(a.cost), "num"], ["Left on", (a) => date(a.sold_on)], ["Price", (a) => (a.sold_for ? money(a.sold_for) : "Scrapped"), "num"]], gone))}
    <p class="muted small">This is the depreciation of your books. Income tax has its own rates, so your accountant works out that figure separately. Ask them to confirm the years and the value at the end.</p>`);
  view.actions = {
    add: () => openForm({
      title: "Add an asset", submit: "Add asset",
      fields: [{ name: "name", label: "What is it?", required: true, placeholder: "CNC lathe 2" }, { name: "kind", label: "Kind", type: "select", required: true, value: "Machinery", options: r.kinds.map((k) => [k.name, `${k.name} (usually ${k.life} years)`]) }, { name: "place", label: "Where is it?" },
        { name: "bought", label: "In use from", type: "date", required: true, value: today() }, { name: "cost", label: "Cost ₹", type: "number", required: true, help: "Without GST that you claim as credit" }, { name: "salvage", label: "Value at the end ₹", type: "number", help: "Often 5% of the cost" },
        { name: "method", label: "How to charge it", type: "select", required: true, value: "SLM", options: [["SLM", "The same each year"], ["WDV", "A rate on what is left"]] }, { name: "life", label: "Years it will last", type: "number", value: 15 }, { name: "rate", label: "Rate a year, %", type: "number", help: "Only for a rate on what is left" },
        { name: "paid_from", label: "The purchase", type: "select", blank: "Is in the books already", options: money_in.map(([code, label]) => [code, `Enter it now, paid from ${label}`]), help: "Choose the first one if it was on a supplier's bill" },
        { heading: "Only for an asset from your earlier books" }, { name: "opening", label: "Depreciation so far ₹", type: "number" }, { name: "opening_on", label: "Up to", type: "date" }],
      onChange: (name, scope) => { if (name === "kind") scope.closest("form").querySelector('[name="life"]').value = r.kinds.find((k) => k.name === scope.closest("form").querySelector('[name="kind"]').value)?.life || 10; },
      onSubmit: (d) => view.post("/assets", d).then((a) => { view.toast(`${a.code} added`); return view.reload(); }),
    }),
    charge: () => openForm({
      title: "Enter depreciation", submit: "Enter it", note: "Brings every asset up to this day, counted by days. What is in the books already is never charged again. Earlier years get their own entry on 31 March.",
      fields: [{ name: "on", label: "Up to", type: "date", required: true, value: today() }],
      onSubmit: (d) => view.post("/assets/depreciation", d).then((x) => { view.toast(x.assets ? `${money(x.total)} entered for ${x.assets} ${x.assets === 1 ? "asset" : "assets"}` : "Nothing to enter: it is up to date"); return view.reload(); }),
    }),
    sell: ({ id }) => {
      const a = kept.find((x) => x.id === id);
      openForm({
        title: `${a.name} is sold or scrapped`, submit: "Take it out of the books", tone: "danger", note: "Depreciation is entered up to that day first. The price against the value left is your gain or loss. This can't be undone here.",
        fields: [{ name: "on", label: "Day it left", type: "date", required: true, value: today() }, { name: "price", label: "Price without GST ₹", type: "number", help: "Leave empty if it was scrapped for nothing" }, { name: "into", label: "The money", type: "select", required: true, value: "1010", options: [...money_in.map(([code, label]) => [code, `Went into ${label}`]), ["invoice", "Is on a sales invoice I made"]], help: "A sale with GST needs an invoice" }],
        onSubmit: (d) => view.post(`/assets/${id}/sold`, d).then((x) => { view.toast(x.gain >= 0 ? `Gain of ${money(x.gain)}` : `Loss of ${money(-x.gain)}`); return view.reload(); }),
      });
    },
  };
}
