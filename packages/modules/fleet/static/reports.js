import { barChart, button, card, columnChart, date, figures, html, money, qty, rupees, table, today } from "/js/ui.js";
import { km } from "./shared.js";

const iso = (d) => d.toLocaleDateString("en-CA");
function periods() {
  const now = new Date(), y = now.getFullYear(), m = now.getMonth();
  return [["month", "This month", iso(new Date(y, m, 1)), today()], ["last", "Last month", iso(new Date(y, m - 1, 1)), iso(new Date(y, m, 0))],
    ["quarter", "Last 90 days", iso(new Date(y, m, now.getDate() - 89)), today()], ["year", "This financial year", iso(new Date(m < 3 ? y - 1 : y, 3, 1)), today()]];
}

export async function reportsTab(view, chosen = "quarter") {
  const list = periods();
  const [, , from, to] = list.find(([id]) => id === chosen);
  const r = await view.get(`/report?from=${from}&to=${to}`);
  const t = r.totals, earns = t.freight > 0;
  view.show(html`
    <div class="actions mb-12">${list.map(([id, name]) => button(name, "period", { id }, id === chosen ? "primary" : ""))}<span class="muted small" style="align-self:center">${date(r.from)} to ${date(r.to)}</span></div>
    ${figures([["Total cost", rupees(t.cost)], ["Cost for each km", t.cost_per_km ? money(t.cost_per_km) : "–", km(t.km)], ["Trips finished", t.trips], earns && ["Freight less costs", rupees(t.freight - t.cost), `${rupees(t.freight)} freight`, t.freight < t.cost]])}
    <div class="grid-2">${card("Cost by month", columnChart(r.months.map((m) => ({ label: new Date(`${m.month}-01T00:00:00`).toLocaleDateString("en-IN", { month: "short" }), value: m.amount }))), { note: "Six months up to the end date" })}
      ${card("Where the money went", r.by_kind.length ? barChart(r.by_kind.map((k) => ({ label: k.label, value: k.amount }))) : html`<p class="muted">No costs in this period.</p>`)}</div>
    ${card("Vehicle by vehicle", table([
      ["Vehicle", (v) => html`<b>${v.reg_no}</b><span class="sub">${v.model}</span>`], ["Trips", (v) => v.trips, "num"], ["Distance", (v) => km(v.km), "num"], ["Fuel", (v) => rupees(v.fuel), "num"], ["Tolls", (v) => rupees(v.tolls), "num"], ["Repairs", (v) => rupees(v.repairs), "num"], ["Papers", (v) => rupees(v.papers), "num"], ["Other", (v) => rupees(v.other), "num"],
      ["Total", (v) => html`<b>${rupees(v.total)}</b>`, "num"], ["Each km", (v) => (v.cost_per_km ? money(v.cost_per_km) : "–"), "num"], ["Mileage", (v) => (v.mileage ? qty(v.mileage) : "–"), "num"], earns && ["Left over", (v) => (v.freight ? html`<span class="${v.left_over < 0 && "late"}">${rupees(v.left_over)}</span>` : "–"), "num"], ["Days off road", (v) => v.days_off_road, "num"],
    ].filter(Boolean), r.vehicles, { empty: "No vehicles yet.", export: "Vehicle report" }), { note: "Left over is freight minus every cost of the vehicle in this period. Loan and driver salary are not included." })}
    ${card("Drivers", table([["Driver", (d) => d.name], ["Trips", (d) => d.trips, "num"], ["Distance", (d) => km(d.km), "num"], ["On time", (d) => `${d.on_time_pct}%`, "num"], ["Stops not done", (d) => d.failed_stops, "num"]], r.drivers, { empty: "No trips finished in this period.", export: "Driver report" }))}`);
  view.actions = { period: ({ id }) => view.go(reportsTab, id) };
}
