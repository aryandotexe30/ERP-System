import { badge, barChart, button, card, date, figures, html, money, openForm, qty, rupees, table } from "/js/ui.js";
import { approves, confirming, km, paymentFields, today, VIA, withGst, writes } from "./shared.js";
import { PAID, tripScreen, voidForm } from "./trips.js";

const vehicleField = (options) => ({ name: "vehicle_id", label: "Vehicle", type: "select", required: true, options: options.vehicles.map((v) => [v.id, `${v.reg_no}${v.model && ` · ${v.model}`}`]) });
const driverField = (options) => ({ name: "driver_id", label: "Driver, if they paid", type: "select", options: options.drivers.map((d) => [d.id, d.name]) });

/** Record a cost, for one trip or for a vehicle. */
export async function expenseForm(view, trip) {
  const options = await view.get("/options");
  const gst = Object.fromEntries(options.expense_kinds.map(([k, , can]) => [k, can]));
  const ways = trip?.status === "settled" ? ["cash", "bank", "fastag", "supplier"] : ["cash", "driver", "fastag", "bank", "supplier"];
  openForm({
    title: "Add a cost", note: trip ? `For ${trip.trip_no}, ${trip.reg_no}` : "Record fuel under Fuel, so the mileage is checked.",
    fields: [...(trip ? [] : [vehicleField(options)]), { name: "kind", label: "What for", type: "select", required: true, options: options.expense_kinds.map(([k, l]) => [k, l]) }, { name: "amount", label: "Amount (₹)", type: "number", required: true },
      { name: "spent_on", label: "Date", type: "date", required: true, value: today() }, ...paymentFields(options, ways, { gst: true }), ...(trip ? [] : [driverField(options)]), { name: "bill_ref", label: "Bill number" }, { name: "note", label: "Note" }],
    onChange: (name, scope) => { if (name === "kind" && !gst[scope.querySelector('[name="kind"]').value]) scope.querySelector('[name="gst_rate"]').value = "0"; },
    live: (d) => (Number(d.gst_rate) > 0 ? html`Bill total <b>${money(withGst(d.amount, d.gst_rate))}</b>` : ""),
    onSubmit: (d) => view.post("/expenses", { ...d, ...(trip && { trip_id: trip.id }) }).then(view.reload),
  });
}

export async function fuelForm(view, trip, vehicleId) {
  const options = await view.get("/options");
  const unitOf = (id) => options.vehicles.find((v) => v.id === id)?.fuel_unit || "L";
  const fixed = trip?.vehicle_id || vehicleId;
  const ways = trip?.status === "settled" ? ["bank", "cash", "fastag", "supplier"] : ["bank", "cash", "driver", "supplier", "fastag"];
  openForm({
    title: "Add fuel", note: trip ? `For ${trip.trip_no}, ${trip.reg_no}` : "Fill the tank fully when you can. Mileage is measured from one full tank to the next.",
    fields: [...(fixed ? [] : [vehicleField(options)]), { name: "filled_on", label: "Date", type: "date", required: true, value: today() }, { name: "odometer", label: "Odometer (km)", type: "number", required: true },
      { name: "quantity", label: fixed ? `Quantity (${unitOf(fixed)})` : "Quantity (litres, kg or kWh)", type: "number", required: true }, { name: "amount", label: "Amount on the bill (₹)", type: "number", required: true },
      ...paymentFields(options, ways), ...(trip ? [] : [driverField(options)]), { name: "station", label: "Pump" }, { name: "bill_ref", label: "Bill number" }, { name: "full_tank", label: "Tank was filled fully", type: "checkbox", value: true }],
    live: (d) => (d.quantity > 0 && d.amount > 0 ? html`Rate <b>${money(d.amount / d.quantity)}</b>` : ""),
    onSubmit: confirming("odometer", (d) => view.post("/fuel", { ...d, ...(trip ? { trip_id: trip.id } : fixed && { vehicle_id: fixed }) }).then(view.reload)),
  });
}

export const fuelTable = (fuel, options, withVehicle = true) => table([
  ["Date", (f) => date(f.filled_on)], withVehicle && ["Vehicle", (f) => f.reg_no], ["Odometer", (f) => km(f.odometer), "num"], ["Filled", (f) => html`${qty(f.quantity)} ${f.unit}${!f.full_tank && html`<span class="sub">Not full</span>`}`, "num"],
  ["Rate", (f) => money(f.rate), "num"], ["Amount", (f) => money(f.amount), "num"],
  ["Mileage", (f) => (f.mileage ? html`<span class="${f.low && "late"}">${f.mileage} km/${f.unit}</span>${f.low && html`<span class="sub">Normal is ${f.normal}</span>`}` : html`<span class="muted">–</span>`), "num"],
  ["Pump", (f) => f.station], ["", (f) => approves() && f.paid_from !== "supplier" && button("Take back", "void", { id: f.expense_id, no: f.expense_no }), "do"],
].filter(Boolean), fuel, options);

export async function fuelTab(view) {
  const { fuel } = await view.get("/fuel");
  const month = fuel.filter((f) => f.filled_on.startsWith(today().slice(0, 7)));
  const latest = new Map();
  for (const f of fuel) if (f.mileage && !latest.has(f.reg_no)) latest.set(f.reg_no, f);
  const low = [...latest.values()].filter((f) => f.low);
  view.show(html`
    ${figures([["Fuel this month", rupees(month.reduce((sum, f) => sum + f.amount, 0)), `${month.length} ${month.length === 1 ? "fill" : "fills"}`], ["Low mileage", low.length, low.length ? low.map((f) => f.reg_no).join(", ") : "All vehicles look normal", low.length > 0]])}
    ${latest.size > 0 && card("Latest mileage", barChart([...latest.values()].map((f) => ({ label: f.reg_no, value: f.mileage, late: f.low })), (v) => `${qty(v)} km per unit`), { note: "From one full tank to the next" })}
    ${card("Fuel", fuelTable(fuel, { empty: "No fuel recorded yet.", search: "Find a vehicle or pump", export: "Fuel" }), { actions: writes() && button("Add fuel", "create", {}, "primary") })}`);
  view.actions = { create: () => fuelForm(view), void: ({ id, no }) => voidForm(view, id, no) };
}

export async function expensesTab(view) {
  const [{ expenses }, tag] = await Promise.all([view.get("/expenses"), view.get("/fastag")]);
  const month = expenses.filter((e) => e.status === "posted" && e.spent_on.startsWith(today().slice(0, 7)));
  view.show(html`
    ${figures([["Spent this month", rupees(month.reduce((sum, e) => sum + e.amount, 0)), "All vehicles, with fuel"], ["FASTag balance", money(tag.balance), tag.balance < 0 ? "Recharges are missing here" : "As recorded here. The bank isn't connected", tag.balance < 0]])}
    ${card("Costs", table([
      ["Number", (e) => html`<span style="white-space:nowrap">${e.expense_no}</span><span class="sub">${date(e.spent_on)}</span>`], ["Vehicle", (e) => e.reg_no], ["What for", (e) => html`${e.label}${(e.note || e.vendor_name) && html`<span class="sub">${[e.vendor_name, e.note].filter(Boolean).join(" · ")}</span>`}`],
      ["Trip", (e) => e.trip_id && button(e.trip_no, "trip", { id: e.trip_id })], ["Paid from", (e) => PAID[e.paid_from]], ["GST back", (e) => (e.tax_amount ? money(e.tax_amount) : ""), "num"], ["Cost", (e) => money(e.amount), "num"],
      ["", (e) => (e.status === "voided" ? badge("cancelled", "Taken back") : approves() && e.paid_from !== "supplier" && button("Take back", "void", { id: e.id, no: e.expense_no })), "do"],
    ], expenses, { empty: "No costs yet. Tolls, repairs and driver costs you add here also go to your accounts.", search: "Find a cost", export: "Vehicle costs" }),
    { actions: writes() && html`${button("Recharge FASTag", "recharge")}${button("Add a cost", "create", {}, "primary")}` })}
    ${tag.recharges.length > 0 && card("FASTag recharges", table([["Date", (r) => date(r.happened_on)], ["From", (r) => PAID[r.via]], ["Note", (r) => r.note], ["Amount", (r) => money(r.amount), "num"]], tag.recharges))}`);
  view.actions = {
    create: () => expenseForm(view),
    trip: ({ id }) => view.jump("trips", tripScreen, id),
    void: ({ id, no }) => voidForm(view, id, no),
    recharge: () => openForm({ title: "Recharge FASTag", note: "Records a recharge you made with your bank. It does not send money.", fields: [{ name: "amount", label: "Amount (₹)", type: "number", required: true }, { name: "via", label: "Paid by", type: "select", required: true, options: VIA, value: "bank" }, { name: "happened_on", label: "Date", type: "date", required: true, value: today() }, { name: "note", label: "Note" }],
      onSubmit: (d) => view.post("/fastag", d).then(view.reload) }),
  };
}
