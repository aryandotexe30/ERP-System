import { badge, button, date, html, openForm, table } from "./kit.js";
import { fact, itemCell, today } from "./shared.js";
import { inspectionScreen } from "./inspections.js";

export async function equipmentTab(view) {
  const { equipment } = await view.get("/equipment");
  view.show(html`<div class="card"><div class="row between mb-12"><h3>Measuring equipment</h3>${button("Add equipment", "create", {}, "primary")}</div>
    ${table([["Code", (e) => button(e.code, "view", { id: e.id })], ["Name", (e) => e.name], ["Serial", (e) => e.serial_no], ["Location", (e) => e.location], ["Range", (e) => e.measuring_range],
      ["Calibrate every", (e) => `${e.interval_days} days`], ["Next due", (e) => date(e.next_due)], ["Status", (e) => badge(e.state)]], equipment, "No equipment yet. Add gauges here to record what each reading was taken with.")}</div>`);
  view.actions = {
    view: ({ id }) => view.go(equipmentScreen, id),
    create: () => openForm({ title: "Add equipment", note: "It can be used for readings once a calibration is recorded.", fields: [{ name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true }, { name: "serial_no", label: "Serial number" },
      { name: "location", label: "Location" }, { name: "measuring_range", label: "Range" }, { name: "interval_days", label: "Calibrate every (days)", type: "number", required: true, value: 365 }],
    onSubmit: async (d) => view.go(equipmentScreen, (await view.post("/equipment", d)).id) }),
  };
}

export async function equipmentScreen(view, id) {
  const e = await view.get(`/equipment/${id}`);
  const doubt = e.in_doubt;
  view.show(html`<div class="card"><div class="row between wrap gap-12"><h3>${e.code} · ${e.name}</h3>${badge(e.state)}</div>
      <div class="facts">${fact("Serial", e.serial_no)}${fact("Location", e.location)}${fact("Range", e.measuring_range)}${fact("Calibrate every", `${e.interval_days} days`)}${fact("Next due", date(e.next_due))}</div>
      <div class="actions">${button("← All equipment", "back")}${e.state !== "retired" && button("Record calibration", "calibrate", {}, "primary")}${e.state !== "retired" && button("Retire", "retire")}</div></div>
    ${doubt.inspections.length > 0 && html`<div class="card"><h3>Readings in doubt</h3><p class="muted small mb-12">The calibration on ${date(doubt.until)} found an error, so these inspections ${doubt.since ? `since ${date(doubt.since)}` : "before it"} may have been measured wrongly.</p>
      ${table([["Inspection", (i) => button(i.insp_no, "inspection", { id: i.id })], ["Item", itemCell], ["Batch", (i) => i.batch_no || ""], ["Result", (i) => badge(i.status)]], doubt.inspections)}</div>`}
    <div class="card"><h3>Calibrations</h3>${table([["Date", (c) => date(c.calibrated_on)], ["Result", (c) => badge(c.result)], ["Error found", (c) => c.error_found], ["Done by", (c) => c.agency], ["Certificate", (c) => c.certificate_no], ["Next due", (c) => date(c.next_due)], ["Notes", (c) => c.notes]], e.calibrations, "Not calibrated yet.")}</div>`);
  view.actions = {
    back: () => view.go(equipmentTab),
    inspection: ({ id: insp }) => view.jump("inspections", inspectionScreen, insp),
    retire: () => openForm({ title: `Retire ${e.code}?`, note: "It can no longer be used for readings. Its history stays.", submit: "Retire", fields: [], onSubmit: () => view.post(`/equipment/${id}/retire`).then(view.reload) }),
    calibrate: () => openForm({
      title: `Calibration of ${e.code}`, fields: [
        { name: "calibrated_on", label: "Date", type: "date", required: true, value: today() },
        { name: "result", label: "Result", type: "select", required: true, options: [["passed", "Accurate"], ["adjusted", "Was off, now corrected"], ["failed", "Failed, take out of use"]] },
        { name: "error_found", label: "Error found" }, { name: "agency", label: "Laboratory or person" }, { name: "certificate_no", label: "Certificate number" }, { name: "next_due", label: "Next due, if not the usual date", type: "date" }, { name: "notes", label: "Notes", type: "textarea" }],
      onSubmit: (d) => view.post(`/equipment/${id}/calibrations`, d).then(view.reload) }),
  };
}
