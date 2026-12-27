import { badge, button, html, openForm, qty } from "./kit.js";

const REFRESH_MS = 20000;
const STATION_KEY = "mfg_kiosk_station";

export async function renderKiosk(view) {
  const { post, get } = view;
  const station = localStorage.getItem(STATION_KEY) || "";
  const [options, { job_cards: cards }] = await Promise.all([
    get("/kiosk/options"),
    get(`/job-cards${station ? `?work_center_id=${encodeURIComponent(station)}` : ""}`),
  ]);
  const jobs = cards.filter((c) => c.status !== "completed" && !c.is_subcontract);
  const machinesOf = (wc) => options.machines.filter((m) => m.work_center_id === wc);
  const names = Object.fromEntries([...options.work_centers, ...options.machines].map((x) => [x.id, x.name]));

  view.show(html`
    <div class="card row between wrap gap-12">
      <label style="margin:0;min-width:240px">Work center
        <select id="mfg-station"><option value="">All work centers</option>
          ${options.work_centers.map((w) => html`<option value="${w.id}">${w.name}</option>`)}</select></label>
      ${button("Report a stoppage", "stoppage")}
    </div>
    ${options.open_downtime.map((d) => html`<div class="error-box row between">
      <span><b>${names[d.machine_id] || names[d.work_center_id]}</b> stopped: ${d.reason}</span>${button("Running again", "resume", { id: d.id })}</div>`)}
    ${jobs.length ? "" : html`<div class="card"><p class="muted">No jobs waiting here. Release a work order to send jobs to the shop floor.</p></div>`}
    <div class="mfg-kiosk">${jobs.map((c) => html`<article class="mfg-job ${c.status === "running" && "is-running"}">
      <div class="row between"><span class="muted small">${c.jc_no} · ${c.work_center}</span>${badge(c.status)}</div>
      <h4>${c.name}</h4>
      <div>${c.item_name} <span class="muted small">${c.sku}</span></div>
      <div><span class="mfg-big">${qty(c.qty_good)}</span> of ${qty(c.qty_planned)} ${c.uom} done${c.qty_rejected ? html` · ${qty(c.qty_rejected)} rejected` : ""}</div>
      <div class="muted small">${qty(c.qty_available)} ready to work on · due ${c.due_date}${c.operator_name && html` · ${c.operator_name}`}${c.machine && html` · ${c.machine}`}</div>
      ${c.running_since && html`<div class="small">Running since ${new Date(c.running_since).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>`}
      ${c.instructions && html`<div class="small">${c.instructions}</div>`}
      <div class="row gap-8">
        ${c.status === "running" ? button("Pause", "pause", { id: c.id }) : c.qty_available > 0 ? button("Start", "start", { id: c.id }, "ok") : ""}
        ${c.qty_available > 0 || c.status !== "pending" ? button("Report", "report", { id: c.id }, "primary") : html`<span class="muted small">Waiting for the previous operation</span>`}
      </div></article>`)}</div>`);

  const picker = view.root.querySelector("#mfg-station");
  picker.value = station;
  picker.onchange = () => {
    localStorage.setItem(STATION_KEY, picker.value);
    view.reload();
  };
  const find = (id) => jobs.find((c) => c.id === id);

  view.actions = {
    start: ({ id }) => {
      const machines = machinesOf(find(id).work_center_id).filter((m) => m.status === "available");
      openForm({
        title: `Start ${find(id).name}`, submit: "Start",
        fields: [
          { name: "operator_name", label: "Your name", placeholder: "Leave blank to use the signed-in name" },
          { name: "machine_id", label: "Machine", type: "select", options: machines.map((m) => [m.id, m.name]), blank: "No machine" },
        ],
        onSubmit: (d) => post(`/job-cards/${id}/start`, d).then(view.reload),
      });
    },
    pause: ({ id }) => post(`/job-cards/${id}/pause`).then(view.reload),
    report: ({ id }) => openForm({
      title: `Report ${find(id).name}`, submit: "Save", note: `${qty(find(id).qty_available)} units ready to book.`,
      fields: [
        { name: "qty_good", label: "Good units", type: "number" },
        { name: "qty_rejected", label: "Rejected units", type: "number" },
        { name: "reject_reason", label: "Reason for rejects" },
        { name: "minutes", label: "Extra minutes not on the clock", type: "number" },
        { name: "complete", label: "This operation is finished", type: "checkbox" },
      ],
      onSubmit: (d) => post(`/job-cards/${id}/report`, d).then(view.reload),
    }),
    stoppage: () => openForm({
      title: "Report a stoppage", submit: "Report", note: "A job running on the machine is paused.",
      fields: [
        { name: "place", label: "What stopped?", type: "select", required: true, options: options.work_centers.flatMap((w) => [
          ...machinesOf(w.id).map((m) => [`${w.id}|${m.id}`, `${w.name}: ${m.name}`]), [`${w.id}|`, `${w.name}: whole work center`]]) },
        { name: "reason", label: "Reason", required: true, placeholder: "Power cut, breakdown, no material…" },
        { name: "category", label: "Kind", type: "select", required: true, value: "unplanned", options: [["unplanned", "Unplanned"], ["planned", "Planned"]] },
      ],
      onSubmit: ({ place, ...d }) => post("/downtime", { ...d, work_center_id: place.split("|")[0], machine_id: place.split("|")[1] }).then(view.reload),
    }),
    resume: ({ id }) => post(`/downtime/${id}/end`).then(view.reload),
  };

  setTimeout(() => {
    if (view.root.isConnected && view.current() && !document.querySelector("dialog[open]") && document.activeElement !== picker) view.reload();
  }, REFRESH_MS);
}
