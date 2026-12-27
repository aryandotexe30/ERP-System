import { button, card, date, figures, html, money, openForm, qty, table } from "/js/ui.js";
import { confirming, km, paymentFields, state, today, withGst, writes } from "./shared.js";
import { vehicleScreen } from "./registry.js";

const JOBS = [["service", "Service"], ["breakdown", "Breakdown"], ["accident", "Accident"], ["tyres", "Tyres"], ["other", "Other work"]];

const left = (p) => [p.km_left !== null && (p.km_left < 0 ? `${qty(-p.km_left)} km over` : `${qty(p.km_left)} km left`), p.days_left !== null && (p.days_left < 0 ? `${-p.days_left} days late` : `${p.days_left} days left`)].filter(Boolean).join(", ");

export const planTable = (plans, options, withVehicle = true) => table([
  withVehicle && ["Vehicle", (p) => button(p.reg_no, "vehicle", { id: p.vehicle_id })], ["Work", (p) => p.task], ["How often", (p) => [p.every_km && `${qty(p.every_km)} km`, p.every_days && `${p.every_days} days`].filter(Boolean).join(" or ")],
  ["Last done", (p) => html`${date(p.last_done_on)}<span class="sub">${km(p.last_done_km)}</span>`], ["Next", (p) => html`<span class="${p.state === "overdue" && "late"}">${left(p)}</span>`], ["Status", (p) => state(p.state)],
  ["", (p) => writes() && html`${button("Book it", "book", { id: p.vehicle_id, plan: p.id, task: p.task, reg: p.reg_no })}${button("Stop", "stopPlan", { id: p.id, task: p.task })}`, "do"],
].filter(Boolean), plans, options);

export const jobTable = (jobs, options, withVehicle = true) => table([
  ["Job", (j) => html`${j.job_no}<span class="sub">${date(j.opened_on)}</span>`], withVehicle && ["Vehicle", (j) => button(j.reg_no, "vehicle", { id: j.vehicle_id })], ["Work", (j) => html`${j.work_done || j.problem}<span class="sub">${[j.label, j.workshop].filter(Boolean).join(" · ")}</span>`],
  ["Days", (j) => (j.off_road ? j.days : "Kept running"), "num"], ["Cost", (j) => (j.cost ? money(j.cost) : ""), "num"], ["Status", (j) => state(j.status)],
  ["", (j) => writes() && j.status === "open" && html`${button("Work is done", "finishJob", { id: j.id, no: j.job_no, vehicle: j.vehicle_id, problem: j.problem, workshop: j.workshop, plans: j.plan_ids, trip: j.trip_id }, "primary")}${button("Cancel", "cancelJob", { id: j.id, no: j.job_no })}`, "do"],
].filter(Boolean), jobs, options);

export async function jobForm(view, vehicle, plan) {
  const options = vehicle ? null : await view.get("/options");
  openForm({
    title: plan ? `Book: ${plan.task}` : "Report a problem", note: vehicle?.reg_no, submit: "Open job",
    fields: [...(vehicle ? [] : [{ name: "vehicle_id", label: "Vehicle", type: "select", required: true, options: options.vehicles.map((v) => [v.id, v.reg_no]) }]),
      { name: "kind", label: "Type of work", type: "select", required: true, options: JOBS, value: plan ? "service" : "breakdown" }, { name: "problem", label: "What is wrong or due", required: true, value: plan?.task }, { name: "workshop", label: "Workshop" }, { name: "opened_on", label: "From", type: "date", required: true, value: today() },
      { name: "off_road", label: "It cannot be used until this is done", type: "checkbox", value: true }],
    onSubmit: (d) => view.post("/jobs", { ...d, ...(vehicle && { vehicle_id: vehicle.id }), plan_ids: plan ? [plan.id] : [] }).then(view.reload),
  });
}

export async function planForm(view, vehicleId) {
  const options = await view.get("/options");
  openForm({
    title: "Add a regular service", note: "You are reminded when either the distance or the time runs out.", submit: "Add",
    fields: [...(vehicleId ? [] : [{ name: "vehicle_id", label: "Vehicle", type: "select", required: true, options: options.vehicles.map((v) => [v.id, v.reg_no]) }]), { name: "task", label: "Work", required: true, placeholder: "Engine oil and filters" },
      { name: "every_km", label: "Every (km)", type: "number" }, { name: "every_days", label: "Every (days)", type: "number" }, { name: "last_done_on", label: "Last done on", type: "date", required: true, value: today() }, { name: "last_done_km", label: "Odometer then (km)", type: "number", help: "Empty means the odometer now" }],
    onSubmit: (d) => view.post("/plans", { ...d, ...(vehicleId && { vehicle_id: vehicleId }) }).then(view.reload),
  });
}

/** Buttons used in both tables, here and on a vehicle's own page. */
export const upkeepActions = (view) => ({
  vehicle: ({ id }) => view.jump("vehicles", vehicleScreen, id),
  book: ({ id, plan, task, reg }) => jobForm(view, { id, reg_no: reg }, { id: plan, task }),
  stopPlan: ({ id, task }) => openForm({ title: `Stop reminding about ${task}?`, submit: "Stop", onSubmit: () => view.post(`/plans/${id}/stop`).then(view.reload) }),
  cancelJob: ({ id, no }) => openForm({ title: `Cancel ${no}?`, note: "Use this when no work was needed. The vehicle can be used again.", submit: "Cancel job", onSubmit: () => view.post(`/jobs/${id}/cancel`).then(view.reload) }),
  finishJob: async (job) => {
    const [options, v] = await Promise.all([view.get("/options"), view.get(`/vehicles/${job.vehicle}`)]);
    openForm({
      title: `${job.no} is done`, note: job.problem, submit: "Save",
      fields: [{ name: "work_done", label: "Work done", required: true, wide: true }, { name: "closed_on", label: "Finished on", type: "date", required: true, value: today() }, { name: "odometer", label: "Odometer (km)", type: "number", required: true, value: v.odometer }, { name: "workshop", label: "Workshop", value: job.workshop },
        { name: "cost", label: "Cost before GST (₹)", type: "number" }, ...paymentFields(options, ["cash", "bank", ...(job.trip ? ["driver"] : []), "supplier"], { gst: true }), { name: "bill_ref", label: "Bill number" },
        ...v.plans.map((p) => ({ name: `plan_${p.id}`, label: `Also covers: ${p.task}`, type: "checkbox", value: job.plans.includes(p.id) }))],
      live: (d) => (d.cost ? html`Bill total <b>${money(withGst(d.cost, d.gst_rate))}</b>` : ""),
      onSubmit: confirming("odometer", async (d) => {
        const plans = v.plans.map((p) => p.id).filter((id) => d[`plan_${id}`]);
        await view.post(`/jobs/${job.id}/finish`, { ...Object.fromEntries(Object.entries(d).filter(([k]) => !k.startsWith("plan_"))), plan_ids: plans });
        view.reload();
      }),
    });
  },
});

export async function upkeepTab(view) {
  const [{ jobs }, { plans }] = await Promise.all([view.get("/jobs"), view.get("/plans")]);
  const open = jobs.filter((j) => j.status === "open"), due = plans.filter((p) => p.state !== "ok");
  view.show(html`${figures([["In the workshop", open.length], ["Service overdue", plans.filter((p) => p.state === "overdue").length, due.length ? `${due.length} need booking` : "", true]])}
    ${card("Workshop jobs", jobTable(jobs, { empty: "No repairs or services recorded yet.", search: "Find a job", export: "Workshop jobs" }), { actions: writes() && button("Report a problem", "job", {}, "primary") })}
    ${card("Regular service", planTable(plans, "Nothing planned. Add engine oil, greasing and the like to be reminded in time."), { actions: writes() && button("Add a service", "plan"), note: "Most urgent first" })}`);
  view.actions = { ...upkeepActions(view), job: () => jobForm(view), plan: () => planForm(view) };
}
