import { bindPeriod, card, figures, html, money, periodBar, qty, query, rupees, statement, table } from "./kit.js";

export async function profitTab(view) {
  const p = await view.get(`/profit${query()}`);
  const of = (type, sign = 1) => p.accounts.filter((a) => a.type === type).map((a) => [a.name, sign * a.amount]);
  const share = p.revenue > 0 ? `${((p.net / p.revenue) * 100).toFixed(1)}% of sales` : "";
  view.show(html`${periodBar()}
    ${figures([["Sales", rupees(p.revenue), "Before GST"], ["Gross profit", rupees(p.gross)], ["Running costs", rupees(p.expenses)], [p.net < 0 ? "Loss" : "Profit", rupees(Math.abs(p.net)), share, p.net < 0]])}
    <div class="grid-2">
      ${card("Profit and loss", statement([...of("revenue"), ["Total income", p.revenue, "total"], ...of("cogs", -1), ["Gross profit", p.gross, "total"], ...of("expense", -1), [p.net < 0 ? "Net loss" : "Net profit", p.net, "total"]]))}
      ${card("Best earners", table([["Item", (i) => i.name], ["Profit", (i) => money(i.profit), "num"], ["Margin", (i) => (i.margin === null ? "–" : `${i.margin}%`), "num"]], p.items.slice(0, 5), "Nothing was sold in this period."), { note: "What was left after the cost of the goods" })}
    </div>
    ${card("Profit by item", table([
      ["Item", (i) => html`${i.name}<span class="sub">${i.sku}</span>`], ["Sold", (i) => `${qty(i.qty)} ${i.uom}`, "num"], ["Sales", (i) => money(i.sales), "num"], ["Cost", (i) => money(i.cost), "num"],
      ["Profit", (i) => html`<b class="${i.profit < 0 && "late"}">${money(i.profit)}</b>`, "num"], ["Margin", (i) => (i.margin === null ? "–" : html`<span class="${i.margin < 0 && "late"}">${i.margin}%</span>`), "num"],
    ], p.items, { search: "Find an item", export: "Profit by item", empty: "Nothing was sold in this period." }), { note: "Before GST and running costs, less returns" })}`);
  bindPeriod(view);
}
