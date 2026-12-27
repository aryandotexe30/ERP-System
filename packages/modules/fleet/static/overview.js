import { button, card, dateTime, empty, figures, html, icon, money, openForm, rupees, table } from "/js/ui.js";
import { km, state, writes } from "./shared.js";
import { driverScreen, vehicleForm, vehicleScreen } from "./registry.js";
import { placeForm, tripForm, tripScreen } from "./trips.js";

const PICTURE = { paper: "folder", missing_paper: "folder", trip: "clock", eway: "alert", settle: "wallet", service: "wrench", mileage: "alert" };
const SHOWN = 7;
let reminded = false;

export async function overviewTab(view, { all = false } = {}) {
  const o = await view.get("/overview");
  // Hands new alerts to the notification module. Each goes out only once, however often this runs.
  if (writes() && !reminded && o.alerts.length) { reminded = true; view.post("/reminders").catch(() => {}); }
  if (!o.vehicles.length) {
    view.show(card("Welcome", empty("Add your vehicles to plan trips, follow fuel and get reminders before a paper ends.", writes() && html`<div class="actions" style="justify-content:center">${button("Add your first vehicle", "first", {}, "primary")}${button("Load sample data", "sample")}</div>`, "truck")));
    view.actions = {
      first: () => vehicleForm(view),
      sample: () => openForm({ title: "Load sample data?", note: "Adds four vehicles with two months of trips, costs and ledger entries to this company. It cannot be removed again, so don't use it with real books.", submit: "Load", onSubmit: async () => { await view.post("/sample-data"); view.toast("Sample data loaded"); view.reload(); } }),
    };
    return;
  }
  const count = (s) => o.vehicles.filter((v) => v.state === s).length;
  const alerts = all ? o.alerts : o.alerts.slice(0, SHOWN);
  const w = writes();
  view.show(html`
    ${figures([["On the road", count("on_road"), `of ${o.vehicles.length} vehicles`], ["Ready to go", count("available")], ["In the workshop", count("in_workshop")],
      ["Spent this month", rupees(o.month.cost), o.month.cost_per_km ? `${money(o.month.cost_per_km)} for each km` : ""]])}
    <div class="grid-main">
      ${card("Needs your attention", alerts.length ? html`<ul class="todo">${alerts.map((a) => html`<li class="${a.level === "danger" ? "is-danger" : a.level === "info" ? "is-info" : ""}"><span class="mark">${icon(PICTURE[a.kind])}</span><div class="what">${a.title}<span class="sub">${a.detail}</span></div><div class="actions">${button("Open", a.ref_type, { id: a.ref_id })}</div></li>`)}</ul>
        ${o.alerts.length > alerts.length && html`<div class="mt-12">${button(`Show ${o.alerts.length - alerts.length} more`, "all")}</div>`}` : empty("Nothing needs you right now.", "", "check"))}
      <div>
        ${card("Leaving next", o.planned.length ? html`<ul class="todo">${o.planned.slice(0, 5).map((t) => html`<li><div class="what"><b>${t.origin} to ${t.destination}</b><span class="sub">${dateTime(t.planned_start)} · ${t.reg_no} · ${t.driver_name}</span></div>${button("Open", "trip", { id: t.id })}</li>`)}</ul>` : html`<p class="muted">No trip is planned.</p>`, { actions: w && button("Plan a trip", "plan", {}, "primary") })}
        ${card("Deliveries waiting for a vehicle", o.waiting.length ? html`<ul class="todo">${o.waiting.map((c) => html`<li><div class="what"><b>${c.customer_name || c.challan_no}</b><span class="sub">${c.challan_no} · ${rupees(c.value)}</span></div>${w && button("Sent another way", "dismiss", { id: c.id, no: c.challan_no })}</li>`)}</ul>` : html`<p class="muted">Deliveries you send from Sales without a courier appear here.</p>`, { actions: w && o.waiting.length > 0 && button("Put on a trip", "load") })}
      </div>
    </div>
    ${card("Where your vehicles are", table([
      ["Vehicle", (v) => button(v.reg_no, "vehicle", { id: v.id })], ["Now", (v) => state(v.state)],
      ["Doing", (v) => (v.trip ? html`${v.trip.origin} to ${v.trip.destination}<span class="sub">${v.trip.stops_total ? `${v.trip.stops_done} of ${v.trip.stops_total} stops done` : v.trip.goods}</span>` : v.job_problem || html`<span class="muted">Parked</span>`)],
      ["Last seen", (v) => (v.trip ? html`${v.trip.last_place}<span class="sub">${dateTime(v.trip.last_seen)}</span>` : "")], ["Driver", (v) => v.trip_driver || v.driver_name], ["Odometer", (v) => km(v.odometer), "num"],
      ["", (v) => v.trip && html`${button("Open trip", "trip", { id: v.trip.id })}${w && button("Update place", "place", { id: v.trip.id, no: v.trip.trip_no })}`, "do"],
    ], o.vehicles), { note: "Places are typed in by the driver or the office. Live GPS isn't connected." })}`);
  view.actions = {
    all: () => view.go(overviewTab, { all: true }),
    vehicle: ({ id }) => view.jump("vehicles", vehicleScreen, id), driver: ({ id }) => view.jump("drivers", driverScreen, id), trip: ({ id }) => view.jump("trips", tripScreen, id),
    plan: () => tripForm(view), load: () => tripForm(view, { deliveries: o.waiting }), place: ({ id, no }) => placeForm(view, id, no),
    dismiss: ({ id, no }) => openForm({ title: `${no} went another way?`, note: "For example, the customer collected it. It leaves this list.", submit: "Yes, remove it", onSubmit: () => view.post(`/consignments/${id}/dismiss`).then(view.reload) }),
  };
}
