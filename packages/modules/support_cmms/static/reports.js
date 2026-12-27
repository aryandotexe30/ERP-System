import { barChart, card, empty, figures, html, qty, rupees, table, today } from "/js/ui.js";
import { contractScreen } from "./contracts.js";
import { assetScreen } from "./equipment.js";
import { CATEGORIES, CHANNELS, choices, link, named, tag, two } from "./shared.js";

const PERIODS = [[30, "30 days"], [90, "90 days"], [365, "A year"]];
const since = (days) => { const d = new Date(`${today()}T12:00:00`); d.setDate(d.getDate() - days); return d.toLocaleDateString("en-CA"); };
const share = (v) => (v === null ? "–" : `${v}%`);

export async function reportsTab(view, days = 90) {
  const r = await view.get(`/reports?from=${since(days)}`);
  const costs = r.equipment.some((e) => "cost" in e);
  const bars = (rows, names) => barChart(rows.map((x) => ({ label: named(names, x.label), value: x.value })), qty);
  view.show(html`${choices(PERIODS, days, "days")}
    ${figures([["Tickets", r.tickets, `${r.sla.solved} solved`], ["Answered in time", share(r.sla.respond_pct)], ["Solved in time", share(r.sla.resolve_pct)], ["Time to solve", r.hours_to_solve === null ? "–" : r.hours_to_solve < 48 ? `${qty(r.hours_to_solve)} h` : `${qty(Math.round(r.hours_to_solve / 2.4) / 10)} days`, "average"],
      ["Customer rating", r.rating === null ? "–" : `${r.rating} of 5`], ["Planned service on time", share(r.planned_on_time_pct)]])}
    ${r.tickets > 0 && html`<div class="grid-2">${card("What customers ask for", bars(r.by_category, CATEGORIES))}${card("How they reach you", bars(r.by_channel, CHANNELS))}</div>`}
    ${card("Machines that cost the most", table([["Machine", (e) => two(link(e.name, "asset", { id: e.id }), e.customer_name || "Your own machine")], ["Breakdowns", (e) => e.failures, "num"], ["Stopped", (e) => (e.down_hours ? `${qty(e.down_hours)} h` : "–"), "num"], ["Average repair", (e) => (e.hours_to_repair ? `${qty(e.hours_to_repair)} h` : "–"), "num"], ["Days between breakdowns", (e) => (e.days_between_failures === null ? "–" : qty(e.days_between_failures)), "num"], ...(costs ? [["Spent", (e) => rupees(e.cost), "num"]] : [])],
      r.equipment, { empty: empty("No finished jobs in this period."), export: "Machine reliability" }), { note: "Repair or replace? Many breakdowns and a high cost say replace." })}
    ${r.contracts.length > 0 && costs && card("Do your contracts pay off?", table([["Contract", (c) => two(link(c.contract_no, "contract", { id: c.id }), c.customer_name)], ["Status", (c) => tag(c.state)], ["Price", (c) => rupees(c.value), "num"], ["Billed", (c) => rupees(c.billed), "num"], ["Spent on service", (c) => rupees(c.cost), "num"], ["Left", (c) => html`<span class="${c.margin < 0 && "late"}">${rupees(c.margin)}</span>`, "num"]], r.contracts, { export: "Contract profit" }), { note: "The whole contract, with the least profitable first." })}
    ${r.technicians.length > 0 && card("Technicians", table([["Name", (t) => t.name], ["Jobs", (t) => t.jobs, "num"], ["Hours", (t) => qty(t.hours), "num"], ["Fixed for good", (t) => share(t.fixed_pct), "num"], ["Rating", (t) => t.rating ?? "–", "num"]], r.technicians, { export: "Technicians" }), { note: "Fixed for good means the same machine did not break down again within 30 days." })}`);
  view.actions = { days: ({ to }) => view.go(reportsTab, to), asset: ({ id }) => view.jump("equipment", assetScreen, id), contract: ({ id }) => view.jump("contracts", contractScreen, id) };
}
