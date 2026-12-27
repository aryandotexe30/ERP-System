import { barChart, button, card, date, dateTime, empty, facts, figures, html, money, openForm, qty, rupees, table } from "/js/ui.js";
import { approves, arrive, FUELS, KINDS, km, label, paperActions, paperForm, papersCard, paperTable, state, today, VIA, writes } from "./shared.js";
import { fuelForm, fuelTable } from "./money.js";
import { tripScreen, voidForm } from "./trips.js";
import { jobForm, jobTable, planForm, planTable, upkeepActions } from "./upkeep.js";

const tripTable = (trips) => table([["Trip", (t) => button(t.trip_no, "trip", { id: t.id })], ["Route", (t) => `${t.origin} to ${t.destination}`], ["Left", (t) => dateTime(t.started_at || t.planned_start)], ["Distance", (t) => (t.km ? km(t.km) : ""), "num"], ["Status", (t) => state(t.status)]], trips, "No trips yet.");

// ── Vehicles ────────────────────────────────────────────────────────────
export async function vehiclesTab(view) {
  const { vehicles } = await view.get("/vehicles");
  arrive("vehicles");
  view.show(card("Vehicles", table([
    ["Vehicle", (v) => button(v.reg_no, "open", { id: v.id })], ["Type", (v) => html`${v.model || label(KINDS, v.kind)}<span class="sub">${label(FUELS, v.fuel_type)}</span>`], ["Usual driver", (v) => v.driver_name || html`<span class="muted">No one</span>`],
    ["Carries", (v) => (v.capacity_kg ? `${qty(v.capacity_kg)} kg` : ""), "num"], ["Odometer", (v) => km(v.odometer), "num"],
    ["Now", (v) => html`${state(v.state)}${(v.trip_to || v.job_problem) && html`<span class="sub">${v.trip_to ? `To ${v.trip_to}` : v.job_problem}</span>`}`],
  ], vehicles, { empty: empty("No vehicles yet. Add your first one to plan trips and get reminders.", "", "truck"), search: "Find a vehicle", export: "Vehicles" }), { actions: writes() && button("Add vehicle", "create", {}, "primary") }));
  view.actions = { open: ({ id }) => view.go(vehicleScreen, id), create: () => vehicleForm(view) };
}

export async function vehicleForm(view, v) {
  const { drivers } = await view.get("/options");
  openForm({
    title: v ? `Change ${v.reg_no}` : "Add vehicle", values: v || {},
    fields: [
      { name: "reg_no", label: "Registration number", required: true, placeholder: "MH 12 AB 1234" }, { name: "model", label: "Make and model", placeholder: "Tata Ace Gold" }, { name: "kind", label: "Type", type: "select", required: true, options: KINDS },
      { name: "fuel_type", label: "Fuel", type: "select", required: true, options: FUELS },
      ...(v ? [] : [{ name: "odometer", label: "Odometer now (km)", type: "number", required: true }, { name: "driver_id", label: "Usual driver", type: "select", blank: "No one yet", options: drivers.map((d) => [d.id, d.name]) }]),
      { name: "capacity_kg", label: "Can carry (kg)", type: "number", help: "Trips over this are refused" }, { name: "tank_size", label: "Tank size (litres, kg or kWh)", type: "number", help: "Bigger fills are refused" },
      { name: "expected_mileage", label: "Normal mileage (km per litre, kg or kWh)", type: "number", help: "You are warned when it drops" },
      { name: "ownership", label: "Ownership", type: "select", required: true, value: "own", options: [["own", "Our own"], ["leased", "Leased"], ["hired", "Hired"]] }, { name: "owner_name", label: "Owner, if not yours" },
      { name: "chassis_no", label: "Chassis number" }, { name: "engine_no", label: "Engine number" }, { name: "bought_on", label: "Bought on", type: "date" }, { name: "notes", label: "Notes", type: "textarea", wide: true },
    ],
    onSubmit: async (d) => {
      const blank = v ? { model: "", capacity_kg: 0, tank_size: 0, expected_mileage: 0, owner_name: "", chassis_no: "", engine_no: "", bought_on: null, notes: "" } : {};
      const saved = v ? await view.put(`/vehicles/${v.id}`, { ...blank, ...d }) : await view.post("/vehicles", d);
      view.go(vehicleScreen, saved.id);
    },
  });
}

export async function vehicleScreen(view, id) {
  const v = await view.get(`/vehicles/${id}`);
  arrive(id);
  const active = v.status === "active", w = writes(), y = v.year;
  view.show(html`
    <section class="card"><div class="card-head"><div><h3>${v.reg_no}</h3><p>${[v.model, label(KINDS, v.kind), label(FUELS, v.fuel_type)].filter(Boolean).join(" · ")}</p></div>${state(v.state)}</div>
      ${facts([["Usual driver", v.driver_name || "No one"], ["Odometer", km(v.odometer)], ["Carries", v.capacity_kg ? `${qty(v.capacity_kg)} kg` : ""], ["Tank", v.tank_size ? `${qty(v.tank_size)} ${v.fuel_unit}` : ""], ["Normal mileage", v.expected_mileage ? `${qty(v.expected_mileage)} km/${v.fuel_unit}` : ""],
        ["Ownership", { own: "Our own", leased: "Leased", hired: "Hired" }[v.ownership]], ["Owner", v.owner_name], ["Bought on", date(v.bought_on)], ["Chassis", v.chassis_no], ["Engine", v.engine_no], ["Notes", v.notes]])}
      <div class="actions">${button("← All vehicles", "back")}${v.trip_id && button(`Open ${v.trip_no}`, "trip", { id: v.trip_id }, "primary")}
        ${active && w && html`${button("Add fuel", "fuel")}${button("Change driver", "driver")}${button("Change details", "edit")}`}${active && approves() && button("Correct odometer", "odometer")}${w && button(active ? "Stop using" : "Use again", "status")}</div></section>
    ${y && figures([["Cost, last 12 months", rupees(y.total), y.cost_per_km ? `${money(y.cost_per_km)} for each km` : ""], ["Distance", km(y.km), `${y.trips} trips`], ["Mileage", y.mileage ? `${y.mileage} km/${v.fuel_unit}` : "–", y.mileage ? "" : "Needs two full tanks"], y.freight > 0 && ["Freight less costs", rupees(y.left_over), `${rupees(y.freight)} earned`, y.left_over < 0]])}
    ${papersCard(v, "vehicle")}
    ${card("Regular service", planTable(v.plans, "Nothing planned. Add engine oil, greasing and the like to be reminded in time.", false), { actions: active && w && button("Add a service", "plan") })}
    ${card("Workshop", jobTable(v.jobs, "Never been in the workshop.", false), { actions: active && w && button("Report a problem", "job") })}
    ${y && y.total > 0 && card("Where the money went", barChart([["Fuel", y.fuel], ["Tolls and parking", y.tolls], ["Repairs and tyres", y.repairs], ["Insurance and papers", y.papers], ["Other", y.other]].map(([l, value]) => ({ label: l, value }))), { note: "Last 12 months" })}
    ${card("Fuel", fuelTable(v.fuel.slice(0, 12), "No fuel recorded yet.", false))}
    ${card("Trips", tripTable(v.trips))}${card("Who drove it", table([["Driver", (d) => d.name], ["From", (d) => date(d.from_date)], ["To", (d) => (d.to_date ? date(d.to_date) : "Now")]], v.drivers, "No usual driver so far."))}`);
  view.actions = {
    ...paperActions(view), ...upkeepActions(view),
    back: () => view.go(vehiclesTab), edit: () => vehicleForm(view, v), fuel: () => fuelForm(view, null, id), trip: ({ id: trip }) => view.jump("trips", tripScreen, trip),
    void: ({ id: e, no }) => voidForm(view, e, no), addPaper: () => paperForm(view, "vehicle", id, v.reg_no), plan: () => planForm(view, id), job: () => jobForm(view, v),
    driver: async () => {
      const { drivers } = await view.get("/options");
      openForm({ title: `Usual driver of ${v.reg_no}`, fields: [{ name: "driver_id", label: "Driver", type: "select", blank: "No one", value: v.driver_id, options: drivers.map((d) => [d.id, d.name]) }, { name: "from_date", label: "From", type: "date", required: true, value: today() }], onSubmit: (d) => view.post(`/vehicles/${id}/driver`, d).then(view.reload) });
    },
    odometer: () => openForm({ title: `Correct the odometer of ${v.reg_no}`, note: "Use this when the meter was replaced or a wrong reading was saved. Distance and mileage start fresh from here.", fields: [{ name: "odometer", label: "Odometer now (km)", type: "number", required: true, value: v.odometer }, { name: "reason", label: "Why", required: true }], onSubmit: (d) => view.post(`/vehicles/${id}/odometer`, d).then(view.reload) }),
    status: () => openForm({ title: active ? `Stop using ${v.reg_no}?` : `Use ${v.reg_no} again?`, note: active ? "It leaves the lists and reminders. Its history stays." : "", submit: active ? "Stop using" : "Use again", onSubmit: () => view.post(`/vehicles/${id}/status`, { active: !active }).then(view.reload) }),
  };
}

// ── Drivers ─────────────────────────────────────────────────────────────
const holds = (d) => (d.balance > 0 ? html`Has ${money(d.balance)}` : d.balance < 0 ? html`<span class="late">You owe ${money(-d.balance)}</span>` : html`<span class="muted">Settled</span>`);

export async function driversTab(view) {
  const { drivers } = await view.get("/drivers");
  arrive("drivers");
  const active = drivers.filter((d) => d.status === "active");
  const out = active.reduce((sum, d) => sum + Math.max(d.balance, 0), 0), owed = active.reduce((sum, d) => sum + Math.max(-d.balance, 0), 0);
  view.show(html`${figures([["Drivers", active.length, `${active.filter((d) => d.state === "on_road").length} on the road`], ["Advances with drivers", money(out)], ["You owe drivers", money(owed), "", owed > 0]])}
    ${card("Drivers", table([
      ["Name", (d) => button(d.name, "open", { id: d.id })], ["Phone", (d) => html`<a href="tel:${d.phone}">${d.phone}</a>`], ["Usual vehicle", (d) => d.vehicle_reg || html`<span class="muted">None</span>`], ["Licence until", (d) => (d.licence_expires ? date(d.licence_expires) : html`<span class="muted">Not recorded</span>`)],
      ["Money", holds, "num"], ["Now", (d) => state(d.state)],
    ], drivers, { empty: empty("No drivers yet. Add the people who drive your vehicles.", "", "users"), search: "Find a driver", export: "Drivers" }), { actions: writes() && button("Add driver", "create", {}, "primary") })}`);
  view.actions = { open: ({ id }) => view.go(driverScreen, id), create: () => driverForm(view) };
}

async function driverForm(view, d) {
  const { users } = await view.get("/options");
  openForm({
    title: d ? `Change ${d.name}` : "Add driver", values: d || {},
    fields: [{ name: "name", label: "Name", required: true }, { name: "phone", label: "Phone", type: "tel", required: true }, { name: "licence_no", label: "Licence number" }, { name: "licence_class", label: "Licence for", placeholder: "LMV-TR, HMV" },
      ...(d ? [] : [{ name: "licence_expires", label: "Licence valid until", type: "date" }]), { name: "joined_on", label: "Joined on", type: "date" }, { name: "emergency_contact", label: "Emergency contact" },
      { name: "user_id", label: "Login for My trips", type: "select", blank: "No login", options: users.map((u) => [u.id, u.name]), help: "Lets the driver update their own trips on a phone. Create the login in Settings with the Driver role" }, { name: "notes", label: "Notes", type: "textarea", wide: true }],
    onSubmit: async (body) => {
      const blank = d ? { licence_no: "", licence_class: "", joined_on: null, emergency_contact: "", user_id: null, notes: "" } : {};
      const saved = d ? await view.put(`/drivers/${d.id}`, { ...blank, ...body }) : await view.post("/drivers", body);
      view.go(driverScreen, saved.id);
    },
  });
}

export async function driverScreen(view, id) {
  const d = await view.get(`/drivers/${id}`);
  arrive(id);
  const active = d.status === "active", w = writes();
  const give = (kind, title, amount) => openForm({ title, fields: [{ name: "amount", label: "Amount (₹)", type: "number", required: true, value: amount }, { name: "via", label: "By", type: "select", required: true, options: VIA, value: "cash" }, { name: "happened_on", label: "Date", type: "date", required: true, value: today() }, { name: "note", label: "Note" }],
    onSubmit: (body) => view.post(`/drivers/${id}/money`, { ...body, kind }).then(view.reload) });
  view.show(html`
    <section class="card"><div class="card-head"><div><h3>${d.name}</h3><p><a href="tel:${d.phone}">${d.phone}</a></p></div>${state(d.state)}</div>
      ${facts([["Usual vehicle", d.vehicle_reg], ["Licence", [d.licence_no, d.licence_class].filter(Boolean).join(" · ")], ["Joined", date(d.joined_on)], ["Emergency contact", d.emergency_contact], ["Notes", d.notes]])}
      <div class="actions">${button("← All drivers", "back")}${active && w && html`${button("Give advance", "advance", {}, "primary")}${d.balance > 0 && button("Take money back", "returned")}${d.balance < 0 && button("Pay what you owe", "paid")}${button("Change details", "edit")}`}${w && button(active ? "Has left" : "Is back", "status")}</div></section>
    ${papersCard(d, "driver")}
    ${card("Advance account", table([["Date", (r) => date(r.day)], ["What", (r) => html`${r.what}${(r.trip_no || r.note) && html`<span class="sub">${[r.trip_no, r.note].filter(Boolean).join(" · ")}</span>`}`], ["Given or spent", (r) => money(r.amount), "num"], ["Still has", (r) => money(r.balance), "num"]], d.account, { empty: "No advance given yet.", export: `Account of ${d.name}` }),
      { note: d.balance > 0 ? `${d.name} still has ${money(d.balance)}` : d.balance < 0 ? `You owe ${d.name} ${money(-d.balance)}` : "Nothing open" })}
    ${card("Trips", tripTable(d.trips))}`);
  view.actions = {
    ...paperActions(view), back: () => view.go(driversTab), edit: () => driverForm(view, d), trip: ({ id: trip }) => view.jump("trips", tripScreen, trip), addPaper: () => paperForm(view, "driver", id, d.name),
    advance: () => give("advance", `Advance to ${d.name}`), returned: () => give("returned", `${d.name} returns money`, d.balance), paid: () => give("paid", `Pay ${d.name}`, -d.balance),
    status: () => openForm({ title: active ? `${d.name} has left?` : `${d.name} is back?`, note: active ? "They leave the lists. Their history stays." : "", submit: active ? "Has left" : "Is back", onSubmit: () => view.post(`/drivers/${id}/status`, { active: !active }).then(view.reload) }),
  };
}

// ── Papers of every vehicle and driver ──────────────────────────────────
export async function papersTab(view) {
  const { documents } = await view.get("/documents");
  const count = (s) => documents.filter((d) => d.state === s).length;
  view.show(html`${figures([["Expired", count("expired"), count("expired") ? "Renew before the next trip" : "", true], ["Ending soon", count("due_soon")], ["Fine", count("ok")]])}
    ${card("Papers", paperTable(documents, { empty: empty("No papers yet. Open a vehicle or driver and add the insurance, permit or licence."), search: "Find a paper or vehicle", export: "Papers" }, true), { note: "Soonest first. A vehicle with an expired paper is held back when you send it out." })}`);
  view.actions = { ...paperActions(view), owner: ({ type, id }) => (type === "vehicle" ? view.jump("vehicles", vehicleScreen, id) : view.jump("drivers", driverScreen, id)) };
}
