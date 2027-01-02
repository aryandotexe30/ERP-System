import { can } from "/js/api.js";
import { button, card, confirmAction, empty, html, openForm, qty, table } from "/js/ui.js";
import { assetScreen } from "./equipment.js";
import { jobScreen } from "./jobs.js";
import { assetOptions, choices, dueCell, link, people, tag, two } from "./shared.js";

export function planEvery(p) {
  const unitWord = p.every_n === 1 ? p.every_unit.slice(0, -1) : `${p.every_n} ${p.every_unit}`;
  return [p.every_n > 0 && `every ${unitWord}`, p.every_reading && `every ${qty(p.every_reading)} ${p.point_unit || "on the meter"}`].filter(Boolean).join(" or ");
}

export async function plansTab(view, kind = "all") {
  const { plans } = await view.get("/plans");
  const live = plans.filter((p) => p.status !== "ended" && (kind === "all" || p.kind === kind));
  view.show(card("Maintenance schedules", html`${choices([["all", "All"], ["plant", "Your own machines"], ["customer", "Customers"]], kind, "kind")}
    ${table([
    ["Service", (p) => two(p.name, planEvery(p))], ["Machine", (p) => two(link(p.asset_name, "asset", { id: p.asset_id }), p.customer_name || "Your own machine")],
    ["Next due", (p) => (p.status === "active" ? (p.due_on ? dueCell(p.due_on) : "After the next reading") : tag(p.status))], ["Meter", (p) => (p.point_name ? two(`${qty(p.point_value)} of ${qty(p.next_due_reading)} ${p.point_unit}`, p.point_name) : "")], ["Technician", (p) => p.assigned_name],
    ["", (p) => html`${p.open_job ? button(p.open_job.job_no, "job", { id: p.open_job.id }) : p.status === "active" && can("cmms.write") && button("Start now", "start", { id: p.id })}${can("cmms.write") && button(p.status === "paused" ? "Resume" : "Pause", "status", { id: p.id, status: p.status === "paused" ? "active" : "paused" })}${can("cmms.write") && !p.contract_id && button("End", "end", { id: p.id })}`, "do"],
  ], live, { empty: empty("Nothing planned. Add a service that repeats, and its job opens by itself before it is due.", "", "clock"), search: "Find a machine or service", export: "Maintenance schedules" })}`,
  { note: "Each job opens by itself when it is due.", actions: can("cmms.write") && button("Add schedule", "create", {}, "primary") }));
  view.actions = {
    kind: ({ to }) => view.go(plansTab, to), create: () => newPlan(view), asset: ({ id }) => view.jump("equipment", assetScreen, id), job: ({ id }) => view.jump("jobs", jobScreen, id),
    start: async ({ id }) => view.jump("jobs", jobScreen, (await view.post(`/plans/${id}/start`)).id), status: ({ id, status }) => view.post(`/plans/${id}/status`, { status }).then(view.reload),
    end: ({ id }) => confirmAction("End this schedule?", "No more jobs open from it. It cannot be started again.", "End schedule", () => view.post(`/plans/${id}/status`, { status: "ended" }).then(view.reload)),
  };
}

export async function newPlan(view, values = {}) {
  const o = await view.get("/options");
  if (!o.assets.length) throw new Error("Add the machine under Equipment first.");
  // The meters depend on the machine, so they are read before the form when it is known, and again when it changes.
  const metersOf = async (asset) => (asset ? (await view.get(`/assets/${asset}`)).points.filter((p) => p.kind === "meter").map((p) => [p.id, `${p.name}${p.unit ? `, ${p.unit}` : ""}`]) : []);
  const meters = await metersOf(values.asset_id);
  const dialog = openForm({
    title: "Add a maintenance schedule", submit: "Save schedule", values: { every_n: 3, every_unit: "months", basis: "done", lead_days: 7, est_minutes: 60, ...values },
    fields: [
      { name: "name", label: "Service", required: true, placeholder: "Quarterly greasing and belt check" }, { name: "asset_id", label: "Machine", type: "select", required: true, options: assetOptions(o.assets) },
      { name: "every_n", label: "Repeat every", type: "number", help: "0 when only the meter counts" }, { name: "every_unit", label: "Unit", type: "select", required: true, options: [["days", "Days"], ["weeks", "Weeks"], ["months", "Months"]] },
      { name: "next_due_on", label: "First due on", type: "date", help: "Left empty, one interval from today" }, { name: "basis", label: "Count the next one from", type: "select", required: true, options: [["done", "The day it was done"], ["fixed", "The planned date"]] },
      { name: "point_id", label: "Also by meter", type: "select", options: meters, blank: "No meter", help: "Add a meter on the machine's page" }, { name: "every_reading", label: "Every how many on the meter", type: "number", placeholder: "500" },
      { name: "lead_days", label: "Open the job this many days early", type: "number" }, { name: "est_minutes", label: "Time needed, in minutes", type: "number" },
      { name: "assigned_to", label: "Technician", type: "select", options: people(o.technicians), blank: "Choose each time" }, { name: "checklist", label: "Checks, one per line", type: "textarea", wide: true, placeholder: "Oil level\nBelt tension\nUnusual noise" }],
    onChange: async (name) => {
      if (name !== "asset_id") return;
      const list = await metersOf(dialog.querySelector("[name=asset_id]").value);
      dialog.querySelector("[name=point_id]").innerHTML = html`<option value="">No meter</option>${list.map(([v, label]) => html`<option value="${v}">${label}</option>`)}`;
    },
    onSubmit: async (d) => { await view.post("/plans", { every_n: 0, ...d }); view.toast("Schedule saved"); view.reload(); },
  });
}
