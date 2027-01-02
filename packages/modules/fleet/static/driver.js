import { button, card, dateTime, empty, html, icon, money, openForm } from "/js/ui.js";
import { confirming, km, state } from "./shared.js";
import { finishForm, stopForm } from "./trips.js";

const COSTS = [["toll", "Toll"], ["parking", "Parking"], ["driver_allowance", "Food and allowance"], ["loading", "Loading and unloading"], ["fine", "Fine or challan"], ["repair", "Repair"], ["other", "Other"]];

/** A driver's own trips, made for a phone. */
export async function driverPage(view) {
  let mine;
  try {
    mine = await view.get("/my/trips");
  } catch (err) {
    if (err.status !== 403) throw err;
    view.show(card("My trips", empty("This page is for drivers. Your login is not linked to a driver. A manager can do that under Drivers, with Change details.", "", "tablet")));
    return;
  }
  const order = { on_road: 0, planned: 1, completed: 2, settled: 3 };
  const trips = mine.trips.sort((a, b) => order[a.status] - order[b.status] || a.planned_start.localeCompare(b.planned_start));
  view.show(html`
    <div class="card row between wrap gap-12"><h3>${mine.driver.name}</h3><div>${mine.holds < 0 ? html`Office owes you <b>${money(-mine.holds)}</b>` : html`Advance with you <b>${money(mine.holds)}</b>`}</div></div>
    ${trips.length ? html`<div class="kiosk">${trips.map((t) => html`<article class="job ${t.status === "on_road" && "is-running"}">
      <div class="row between gap-12"><h4>${t.origin} to ${t.destination}</h4>${state(t.status === "completed" ? "done" : t.status)}</div>
      <div>${t.reg_no}${t.goods && ` · ${t.goods}`}<br><span class="muted">${t.trip_no} · ${t.status === "planned" ? `Leaves ${dateTime(t.planned_start)}` : t.ended_at ? `Finished ${dateTime(t.ended_at)}` : `Be done by ${dateTime(t.planned_end)}`}</span></div>
      ${["on_road", "planned"].includes(t.status) && t.stops.length > 0 && html`<ul class="todo">${t.stops.map((s) => html`<li class="${s.status === "failed" ? "is-danger" : "is-info"}"><span class="mark">${s.status === "done" ? icon("check") : s.seq}</span><div class="what"><b>${s.place}</b><span class="sub">${s.party_name}</span></div>${t.status === "on_road" && s.status === "pending" && button("Mark done", "stop", { trip: t.id, id: s.id })}</li>`)}</ul>`}
      ${t.status === "planned" && html`<div class="actions">${button("Start trip", "start", { id: t.id }, "ok")}</div>`}
      ${t.status === "on_road" && html`<div class="actions">${button("I am at…", "place", { id: t.id })}${button("I paid", "cost", { id: t.id })}</div><div class="actions">${button("Fuel", "fuel", { id: t.id })}${button("Finish", "finish", { id: t.id }, "primary")}</div>`}
    </article>`)}</div>` : card("My trips", empty("No trips for you right now.", "", "truck"))}`);
  const trip = (id) => trips.find((t) => t.id === id);
  view.actions = {
    start: ({ id }) => openForm({ title: "Start trip", submit: "Start", fields: [{ name: "start_odometer", label: "Odometer now (km)", type: "number", required: true, value: trip(id).vehicle_odometer }],
      onSubmit: confirming("start_odometer", async (d) => { await view.post(`/my/trips/${id}/start`, d); view.reload(); }) }),
    stop: ({ trip: t, id }) => stopForm(view, `/my/stops/${id}/result`, trip(t).stops.find((s) => s.id === id)),
    place: ({ id }) => openForm({ title: "Where are you?", submit: "Send", fields: [{ name: "place", label: "Place", required: true }, { name: "kind", label: "What happened", type: "select", required: true, value: "passed", options: [["passed", "Driving"], ["halt", "Stopped for a break"], ["delay", "Stuck or delayed"], ["breakdown", "Vehicle broke down"]] }, { name: "note", label: "Note", wide: true }],
      onSubmit: (d) => view.post(`/my/trips/${id}/log`, d).then(view.reload) }),
    cost: ({ id }) => openForm({ title: "What did you pay?", note: "It is taken from your advance.", fields: [{ name: "kind", label: "What for", type: "select", required: true, options: COSTS }, { name: "amount", label: "Amount (₹)", type: "number", required: true }, { name: "note", label: "Note" }],
      onSubmit: (d) => view.post(`/my/trips/${id}/expense`, d).then(view.reload) }),
    fuel: ({ id }) => openForm({ title: "Fuel you paid for", note: "It is taken from your advance.", fields: [{ name: "quantity", label: "Quantity on the bill", type: "number", required: true }, { name: "amount", label: "Amount (₹)", type: "number", required: true }, { name: "odometer", label: "Odometer now (km)", type: "number", required: true, help: `Last known: ${km(trip(id).vehicle_odometer)}` }, { name: "station", label: "Pump" }, { name: "full_tank", label: "Tank was filled fully", type: "checkbox" }],
      onSubmit: confirming("odometer", (d) => view.post(`/my/trips/${id}/fuel`, d).then(view.reload)) }),
    finish: ({ id }) => finishForm(view, `/my/trips/${id}/finish`, trip(id)),
  };
}
