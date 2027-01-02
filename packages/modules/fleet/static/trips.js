import { badge, button, card, date, dateTime, empty, facts, figures, html, money, openForm, openSheet, qty, rupees, statement, table } from "/js/ui.js";
import { approves, arrive, confirming, fromInput, GST, km, paymentFields, state, today, toInput, VIA, withGst, writes } from "./shared.js";
import { expenseForm, fuelForm } from "./money.js";

const route = (t) => html`${t.origin} to ${t.destination}`;
const soon = (hours) => { const d = new Date(Date.now() + hours * 3600000); d.setMinutes(0, 0, 0); return toInput(d); };

export async function tripsTab(view) {
  const { trips } = await view.get("/trips");
  arrive("trips");
  const count = (s) => trips.filter((t) => t.status === s).length;
  const week = weekPlan(trips);
  view.show(html`
    ${figures([["On the road", count("on_road"), trips.some((t) => t.status === "on_road" && t.late) && "One or more is late", true], ["Planned", count("planned")], ["Back, not settled", count("completed")]])}
    ${week}
    ${card("All trips", table([
      ["Trip", (t) => button(t.trip_no, "open", { id: t.id })],
      ["Route", (t) => html`${route(t)}${t.customer_name && html`<span class="sub">${t.customer_name}</span>`}`],
      ["Vehicle", (t) => html`${t.reg_no}<span class="sub">${t.driver_name}</span>`],
      ["Leaves", (t) => html`${dateTime(t.started_at || t.planned_start)}${t.late && html`<span class="sub late">${t.status === "planned" ? "Not left yet" : "Late"}</span>`}`],
      ["Distance", (t) => (t.km ? km(t.km) : ""), "num"], ["Cost with fuel", (t) => (t.cost + t.fuel_estimate ? rupees(t.cost + t.fuel_estimate) : ""), "num"], ["Freight", (t) => (t.freight_amount ? rupees(t.freight_amount) : ""), "num"],
      ["Status", (t) => state(t.status)],
    ], trips, { empty: empty("No trips yet. Plan one to send a vehicle out.", "", "truck"), search: "Find a trip, place or vehicle", export: "Trips" }),
    { actions: writes() && button("Plan a trip", "create", {}, "primary") })}`);
  view.actions = { open: ({ id }) => view.go(tripScreen, id), create: () => tripForm(view) };
}

/** Who goes where over the next seven days, so gaps and clashes are easy to see. */
function weekPlan(trips) {
  const open = trips.filter((t) => ["planned", "on_road"].includes(t.status));
  if (!open.length) return "";
  const days = Array.from({ length: 7 }, (_, n) => { const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + n); return d; });
  const rows = [...new Set(open.map((t) => t.reg_no))].sort().map((reg_no) => ({ reg_no }));
  const on = (reg, d) => open.filter((t) => t.reg_no === reg && new Date(t.started_at || t.planned_start) < new Date(d.getTime() + 86400000) && new Date(t.planned_end) >= d);
  return card("Next 7 days", table([["Vehicle", (r) => html`<b>${r.reg_no}</b>`], ...days.map((d) => [d.toLocaleDateString("en-IN", { weekday: "short", day: "numeric" }),
    (r) => { const list = on(r.reg_no, d); return list.length ? list.map((t) => button(t.destination, "open", { id: t.id })) : html`<span class="muted">Free</span>`; }])], rows));
}

export async function tripForm(view, { trip, deliveries } = {}) {
  const options = await view.get("/options");
  if (!options.vehicles.length) throw new Error("Add a vehicle first, under Vehicles.");
  if (!options.drivers.length) throw new Error("Add a driver first, under Drivers.");
  const waiting = [...options.consignments, ...(trip?.stops || []).filter((s) => s.consignment_id).map((s) => ({ id: s.consignment_id, challan_no: s.challan_no, customer_name: s.party_name }))];
  const stops = trip?.stops.map((s) => ({ place: s.place, party_name: s.party_name, consignment_id: s.consignment_id }))
    || (deliveries || []).map((c) => ({ consignment_id: c.id, party_name: c.customer_name }));
  const vehicleOf = (id) => options.vehicles.find((v) => v.id === id);
  openForm({
    title: trip ? `Change ${trip.trip_no}` : "Plan a trip", submit: trip ? "Save" : "Plan trip",
    values: trip ? { ...trip, planned_start: toInput(trip.planned_start), planned_end: toInput(trip.planned_end), eway_valid_until: trip.eway_valid_until ? toInput(trip.eway_valid_until) : "", stops } : { stops: stops.length ? stops : [{}] },
    fields: [
      { name: "vehicle_id", label: "Vehicle", type: "select", required: true, options: options.vehicles.map((v) => [v.id, `${v.reg_no}${v.model && ` · ${v.model}`}`]) },
      { name: "driver_id", label: "Driver", type: "select", required: true, options: options.drivers.map((d) => [d.id, d.name]) },
      { name: "origin", label: "From", required: true }, { name: "destination", label: "To", required: true },
      { name: "planned_start", label: "Leaves at", type: "datetime-local", required: true, value: soon(1) }, { name: "planned_end", label: "Back or done by", type: "datetime-local", required: true, value: soon(11) },
      { name: "goods", label: "Goods" }, { name: "load_kg", label: "Load (kg)", type: "number" }, { name: "planned_km", label: "Expected distance (km)", type: "number" }, { name: "helper_name", label: "Helper" },
      ...(options.customers.length ? [{ name: "customer_id", label: "Customer who pays freight", type: "select", blank: "No one, our own delivery", options: options.customers.map((c) => [c.id, c.name]) }, { name: "freight_amount", label: "Freight before GST (₹)", type: "number" }] : []),
      ...paperFields(),
      { name: "stops", label: "Stops on the way", rows: [
        ...(waiting.length ? [{ name: "consignment_id", label: "Delivery challan", type: "select", options: waiting.map((c) => [c.id, `${c.challan_no} · ${c.customer_name}`]) }] : []),
        { name: "place", label: "Place", lead: true }, { name: "party_name", label: "Who" }] },
    ],
    onChange: (name, scope) => {
      if (name === "vehicle_id") { const usual = vehicleOf(scope.querySelector('[name="vehicle_id"]').value)?.driver_id; if (usual) scope.querySelector('[name="driver_id"]').value = usual; }
      if (name === "consignment_id") { const found = waiting.find((c) => c.id === scope.querySelector('[name="consignment_id"]').value); if (found) scope.querySelector('[name="party_name"]').value = found.customer_name; }
    },
    live: (d) => { const v = vehicleOf(d.vehicle_id); return v?.capacity_kg ? html`<span class="${Number(d.load_kg) > v.capacity_kg ? "late" : "muted"}">Carries up to ${qty(v.capacity_kg)} kg</span>` : ""; },
    onSubmit: async (d) => {
      const body = { goods: "", helper_name: "", load_kg: 0, planned_km: 0, customer_id: null, freight_amount: 0, lr_no: "", eway_bill_no: "", ...d, planned_start: fromInput(d.planned_start), planned_end: fromInput(d.planned_end),
        eway_valid_until: fromInput(d.eway_valid_until), stops: d.stops.filter((s) => s.place || s.consignment_id || s.party_name) };
      const saved = trip ? await view.put(`/trips/${trip.id}`, body) : await view.post("/trips", body);
      view.go(tripScreen, saved.id);
    },
  });
}

const paperFields = () => [
  { name: "lr_no", label: "LR or bilty number" }, { name: "eway_bill_no", label: "E-way bill number", help: "Make it on the government portal and type it here" }, { name: "eway_valid_until", label: "E-way bill valid until", type: "datetime-local" }];

const LOG = { started: "Left", passed: "Passed", halt: "Halted at", delay: "Delayed at", breakdown: "Broke down at", stop_done: "Done at", stop_failed: "Not done at", finished: "Finished at" };

export function placeForm(view, id, tripNo, after = view.reload) {
  openForm({
    title: `Where is ${tripNo}?`, note: "Ask the driver and note it here. Live GPS isn't connected.", submit: "Save place",
    fields: [{ name: "place", label: "Place", required: true }, { name: "kind", label: "What happened", type: "select", required: true, value: "passed", options: [["passed", "Passed"], ["halt", "Halted"], ["delay", "Delayed"], ["breakdown", "Broke down"]] },
      { name: "at", label: "When", type: "datetime-local", value: toInput(Date.now()), required: true }, { name: "note", label: "Note", type: "textarea", wide: true, help: "For a breakdown, write what is wrong. A repair job is opened." }],
    onSubmit: async (d) => { await view.post(`/trips/${id}/log`, { ...d, at: fromInput(d.at) }); after(); },
  });
}

export function stopForm(view, path, stop, done = view.reload) {
  openForm({
    title: stop.place, note: stop.party_name, submit: "Save",
    fields: [{ name: "result", label: "What happened", type: "select", required: true, value: "done", options: [["done", stop.kind === "pickup" ? "Picked up" : "Delivered"], ["failed", "Could not be done"]] },
      { name: "received_by", label: "Received by" }, { name: "at", label: "When", type: "datetime-local", required: true, value: toInput(Date.now()) },
      { name: "note", label: "Note", type: "textarea", wide: true, help: "Needed when it could not be done" }],
    onSubmit: async (d) => { await view.post(path, { ...d, at: fromInput(d.at) }); done(); },
  });
}

export async function tripScreen(view, id) {
  const t = await view.get(`/trips/${id}`);
  arrive(id);
  const planned = t.status === "planned", moving = t.status === "on_road", back = ["completed", "settled"].includes(t.status);
  const w = writes(), a = approves();
  const byKind = new Map();
  for (const e of t.expenses) if (e.status === "posted") byKind.set(e.label, (byKind.get(e.label) || 0) + e.amount);
  const maps = `https://www.google.com/maps/dir/?api=1&origin=${encodeURIComponent(t.origin)}&destination=${encodeURIComponent(t.destination)}${t.stops.length ? `&waypoints=${encodeURIComponent(t.stops.map((s) => s.place).join("|"))}` : ""}`;
  view.show(html`
    <section class="card">
      <div class="card-head"><div><h3>${t.trip_no} · ${route(t)}</h3><p>${t.reg_no}${t.model && `, ${t.model}`} · ${t.driver_name}, <a href="tel:${t.driver_phone}">${t.driver_phone}</a></p></div>${state(t.status)}</div>
      ${t.blocks.length > 0 && html`<div class="error-box mb-12" role="alert"><b>This vehicle should not leave.</b> ${t.blocks.join(". ")}.</div>`}
      ${t.override_note && html`<p class="late mb-12">Sent out anyway. ${t.override_note}</p>`}${t.cancel_reason && html`<p class="muted">Cancelled: ${t.cancel_reason}</p>`}
      ${facts([["Leaves", dateTime(t.planned_start)], ["Done by", html`${dateTime(t.planned_end)}${moving && t.late && html` <span class="late">late</span>`}`], ["Left at", dateTime(t.started_at)], ["Finished", dateTime(t.ended_at)],
        ["Distance", t.km ? km(t.km) : t.planned_km ? `${km(t.planned_km)} expected` : ""], ["Goods", t.goods], ["Load", t.load_kg ? `${qty(t.load_kg)} kg` : ""], ["Helper", t.helper_name], ["LR or bilty", t.lr_no],
        ["E-way bill", t.eway_bill_no], ["E-way bill until", dateTime(t.eway_valid_until)], ["Customer", t.customer_name], ["Invoice", t.invoice_no]])}
      <div class="actions">${button("← All trips", "back")}
        ${planned && w && button("Send out", "start", {}, "primary")}${moving && w && button("Where is it?", "place", {}, "primary")}${moving && w && button("Finish trip", "finish")}
        ${t.status === "completed" && a && button("Settle with driver", "settle", {}, "primary")}${back && a && t.freight_amount > 0 && !t.invoice_id && button("Bill the freight", "bill")}
        ${["planned", "on_road", "completed"].includes(t.status) && w && button("Give advance", "advance")}${t.status !== "cancelled" && w && html`${button("Add cost", "cost")}${button("Add fuel", "fuel")}`}
        ${t.status !== "cancelled" && w && button("Change", "edit")}${button("Print trip sheet", "print")}${planned && w && button("Cancel trip", "cancel")}</div>
    </section>
    <div class="grid-main"><div>
      ${card("Stops", table([["Place", (s) => html`${s.seq}. ${s.place}${s.party_name && html`<span class="sub">${s.party_name}</span>`}`], ["Challan", (s) => s.challan_no],
        ["Result", (s) => html`${state(s.status)}${s.done_at && html`<span class="sub">${dateTime(s.done_at)}</span>`}`], ["Received by", (s) => html`${s.received_by}${s.note && html`<span class="sub">${s.note}</span>`}`],
        ["", (s) => moving && w && s.status === "pending" && button("Mark done", "stop", { id: s.id }), "do"]], t.stops, "No stops were planned."))}
      ${card("Costs", table([["What for", (e) => html`${e.label}<span class="sub">${date(e.spent_on)}${e.note && ` · ${e.note}`}</span>`], ["Paid from", (e) => PAID[e.paid_from]], ["Amount", (e) => money(e.amount), "num"],
        ["", (e) => (e.status === "voided" ? badge("cancelled", "Taken back") : a && e.paid_from !== "supplier" && button("Take back", "void", { id: e.id, no: e.expense_no })), "do"]], t.expenses, "No costs yet."))}
    </div><div>
      ${card(back && t.freight_amount ? "Did it pay?" : back ? "What it cost" : "Cost so far", html`${statement([
        t.freight_amount && back && ["Freight", t.freight_amount], ...[...byKind].map(([k, v]) => [k, back && t.freight_amount ? -v : v]),
        t.fuel_estimate > 0 && ["Fuel, estimated from the distance", t.freight_amount ? -t.fuel_estimate : t.fuel_estimate],
        back && t.freight_amount ? ["Left over", t.profit ?? t.freight_amount - t.cost, "total"] : ["Total", t.cost + t.fuel_estimate, "total"]])}
        ${back && !t.fuel_known && html`<p class="late small mt-8">Fuel is not counted yet. Add a fill for this vehicle.</p>`}
        ${t.cost_per_km && html`<p class="muted small mt-8">${money(t.cost_per_km)} for each km</p>`}${!back && t.freight_amount > 0 && html`<p class="muted small mt-8">Freight agreed: ${money(t.freight_amount)}</p>`}`)}
      ${card("Driver's money", html`${statement([...t.driver_money.map((m) => [`${{ advance: "Advance given", returned: "Returned", paid: "Paid to driver" }[m.kind]}, ${date(m.happened_on)}`, m.kind === "returned" ? -m.amount : m.amount]),
        ["Spent from it", -t.expenses.filter((e) => e.paid_from === "driver" && e.status === "posted").reduce((sum, e) => sum + e.amount + e.tax_amount, 0)],
        [t.driver_holds < 0 ? `You owe ${t.driver_name}` : `${t.driver_name} still has`, Math.abs(t.driver_holds), "total"]])}`)}
      ${card("The route", t.log.length ? html`<ul class="todo">${t.log.map((e) => html`<li class="${["breakdown", "stop_failed", "delay"].includes(e.kind) ? "is-danger" : "is-info"}"><div class="what">${LOG[e.kind]} ${e.place}<span class="sub">${dateTime(e.happened_at)}${e.odometer && ` · ${km(e.odometer)}`}${e.note && ` · ${e.note}`}</span></div></li>`)}</ul>` : html`<p class="muted">The trip has not left yet.</p>`,
        { note: "Typed in by the driver or the office. Live GPS isn't connected.", actions: html`<a class="btn sm" href="${maps}" target="_blank" rel="noopener noreferrer">Google Maps</a>` })}
    </div></div>`);
  view.actions = {
    back: () => view.go(tripsTab),
    edit: () => (planned ? tripForm(view, { trip: t }) : detailsForm(view, t)),
    place: () => placeForm(view, id, t.trip_no),
    stop: ({ id: stop }) => stopForm(view, `/stops/${stop}/result`, t.stops.find((s) => s.id === stop)),
    cost: () => expenseForm(view, t),
    fuel: () => fuelForm(view, t),
    print: () => printSheet(t, view),
    cancel: () => openForm({ title: `Cancel ${t.trip_no}?`, note: "Its deliveries wait for another trip.", submit: "Cancel trip", fields: [{ name: "reason", label: "Why", required: true, wide: true }], onSubmit: (d) => view.post(`/trips/${id}/cancel`, d).then(view.reload) }),
    start: async () => {
      const { odometer } = await view.get(`/vehicles/${t.vehicle_id}`);
      openForm({
        title: `Send out ${t.reg_no}`, note: t.blocks.length ? `${t.blocks.join(". ")}. ${a ? "Give a reason to send it anyway." : "Renew it, or ask your manager."}` : "", submit: "Send out",
        fields: [{ name: "start_odometer", label: "Odometer now (km)", type: "number", required: true, value: odometer }, { name: "at", label: "Left at", type: "datetime-local", required: true, value: toInput(Date.now()) },
          ...(t.blocks.length && a ? [{ name: "override_reason", label: "Why it must go anyway", required: true, wide: true, help: "Kept with the trip" }] : [])],
        onSubmit: confirming("start_odometer", async (d) => { await view.post(`/trips/${id}/start`, { ...d, at: fromInput(d.at) }); view.reload(); }),
      });
    },
    finish: () => finishForm(view, `/trips/${id}/finish`, t),
    advance: () => openForm({ title: `Advance to ${t.driver_name}`, fields: [{ name: "amount", label: "Amount (₹)", type: "number", required: true }, { name: "via", label: "Paid by", type: "select", required: true, options: VIA, value: "cash" }],
      onSubmit: (d) => view.post(`/drivers/${t.driver_id}/money`, { ...d, kind: "advance", trip_id: id }).then(view.reload) }),
    settle: () => {
      const owed = t.driver_holds < 0, open = Math.abs(t.driver_holds);
      openForm({ title: `Settle with ${t.driver_name}`, submit: "Settle", note: !open ? "Everything matches. Nothing has to change hands." : `${owed ? `You owe ${t.driver_name}` : `${t.driver_name} still has`} ${money(open)}. Check the bills before you settle.`,
        fields: open ? [{ name: "amount", label: owed ? "You pay now (₹)" : "Returned now (₹)", type: "number", value: open, help: "Any rest stays in the driver's account" }, { name: "via", label: "By", type: "select", required: true, options: VIA, value: "cash" }, { name: "happened_on", label: "Date", type: "date", required: true, value: today() }] : [],
        onSubmit: (d) => view.post(`/trips/${id}/settle`, d).then(view.reload) });
    },
    bill: () => openForm({ title: `Bill ${t.customer_name}`, submit: "Make invoice", note: "The invoice appears in Accounts and in what the customer owes you.", fields: [{ name: "gst_rate", label: "GST on freight", type: "select", required: true, value: "5", options: [["0", "0%, customer pays GST directly"], ...GST.slice(1)], help: "Ask your accountant which rate you chose for transport" }, { name: "issue_date", label: "Invoice date", type: "date", required: true, value: today() }],
      live: (d) => html`Total <b>${money(withGst(t.freight_amount, d.gst_rate))}</b>`, onSubmit: (d) => view.post(`/trips/${id}/bill`, d).then(view.reload) }),
    void: ({ id: expense, no }) => voidForm(view, expense, no),
  };
}

export const PAID = { cash: "Cash", bank: "Bank", fastag: "FASTag", driver: "Driver's advance", supplier: "On credit" };
export const voidForm = (view, id, no) => openForm({ title: `Take back ${no}?`, note: "The opposite entry is posted in your accounts today. The original stays visible.", submit: "Take back", fields: [{ name: "reason", label: "Why", required: true, wide: true }], onSubmit: (d) => view.post(`/expenses/${id}/void`, d).then(view.reload) });

export const finishForm = (view, path, t, done = view.reload) => openForm({
  title: `Finish ${t.trip_no}`, submit: "Finish trip", note: `It started at ${km(t.start_odometer)}.`,
  fields: [{ name: "end_odometer", label: "Odometer now (km)", type: "number", required: true }, { name: "at", label: "Finished at", type: "datetime-local", required: true, value: toInput(Date.now()) }, { name: "place", label: "Where it is now", value: t.origin }],
  live: (d) => (Number(d.end_odometer) > t.start_odometer ? html`Distance <b>${km(d.end_odometer - t.start_odometer)}</b>` : ""),
  onSubmit: confirming("end_odometer", async (d) => { await view.post(path, { ...d, at: fromInput(d.at) }); done(); }),
});

async function detailsForm(view, t) {
  const { customers } = await view.get("/options");
  openForm({
    title: `Change ${t.trip_no}`, note: "The vehicle has already left, so only these can change.", values: { ...t, eway_valid_until: t.eway_valid_until ? toInput(t.eway_valid_until) : "" },
    fields: [{ name: "goods", label: "Goods" }, ...(customers.length && !t.invoice_id ? [{ name: "customer_id", label: "Customer who pays freight", type: "select", blank: "No one, our own delivery", options: customers.map((c) => [c.id, c.name]) }, { name: "freight_amount", label: "Freight before GST (₹)", type: "number" }] : []), ...paperFields(), { name: "notes", label: "Notes", type: "textarea", wide: true }],
    onSubmit: (d) => view.put(`/trips/${t.id}`, { goods: "", lr_no: "", eway_bill_no: "", notes: "", ...(customers.length && !t.invoice_id ? { customer_id: null, freight_amount: 0 } : {}), ...d, eway_valid_until: fromInput(d.eway_valid_until) }).then(view.reload),
  });
}

function printSheet(t, view) {
  const blank = html`<span style="display:inline-block;min-width:130px;border-bottom:1px solid #888">&nbsp;</span>`;
  const rows = t.stops.length ? t.stops : [{ seq: 1, place: t.destination, party_name: t.customer_name, challan_no: "" }];
  openSheet(html`<header><div><h2>Trip sheet ${t.trip_no}</h2>${t.origin} to ${t.destination}</div><div>${date(t.planned_start)}<br>${t.reg_no}${t.model && html`<br>${t.model}`}</div></header>
    <div class="parties"><div><b>Driver</b><br>${t.driver_name}<br>${t.driver_phone}${t.helper_name && html`<br>Helper: ${t.helper_name}`}</div><div><b>Goods</b><br>${t.goods || "–"}${t.load_kg ? html`<br>${qty(t.load_kg)} kg` : ""}</div>
      <div>${t.lr_no && html`<b>LR</b> ${t.lr_no}<br>`}${t.eway_bill_no && html`<b>E-way bill</b> ${t.eway_bill_no}<br>`}${t.eway_valid_until && html`Valid until ${dateTime(t.eway_valid_until)}`}</div></div>
    <table><thead><tr><th>Stop</th><th>Place</th><th>For</th><th>Challan</th><th>Time</th><th>Received by, signature</th></tr></thead><tbody>${rows.map((s) => html`<tr><td>${s.seq}</td><td>${s.place}</td><td>${s.party_name}</td><td>${s.challan_no}</td><td>${s.done_at ? dateTime(s.done_at) : ""}</td><td style="height:44px">${s.received_by}</td></tr>`)}</tbody></table>
    <div class="parties"><div>Odometer out: ${t.start_odometer ? km(t.start_odometer) : blank}<br><br>Odometer in: ${t.end_odometer ? km(t.end_odometer) : blank}</div><div>Advance given: ${money(t.driver_money.filter((m) => m.kind === "advance").reduce((sum, m) => sum + m.amount, 0))}<br><br>Spent: ${blank}</div></div>
    <div class="parties" style="margin-top:36px"><div>${blank}<br>Driver</div><div>${blank}<br>Sent out by</div></div>`);
}
