import { badge, button, date, html, openForm, table } from "./kit.js";
import { fact, today, when } from "./shared.js";

const AREAS = [["people", "People"], ["machine", "Machine"], ["method", "Method"], ["material", "Material"], ["measurement", "Measurement"], ["environment", "Environment"]];
const KINDS = [["containment", "Contain the problem now"], ["corrective", "Correct the cause"], ["preventive", "Prevent it elsewhere"]];
const state = (c) => html`${badge(c.status)} ${c.overdue && badge("overdue")}`;

export function startCapa(view, sourceType, sourceId, title, problem) {
  openForm({
    title: "Start a corrective action", submit: "Start",
    fields: [
      { name: "title", label: "Title", required: true, value: title }, { name: "capa_type", label: "Type", type: "select", required: true, value: "corrective", options: [["corrective", "Corrective: it happened"], ["preventive", "Preventive: it could happen"]] },
      { name: "owner_name", label: "Responsible person" }, { name: "due_date", label: "Finish by", type: "date" }, { name: "problem", label: "The problem", type: "textarea", required: true, value: problem }],
    onSubmit: async (d) => view.jump("capas", capaScreen, (await view.post("/capas", { ...d, source_type: sourceType, source_id: sourceId })).id),
  });
}

export async function capasTab(view) {
  const { capas } = await view.get("/capas");
  view.show(html`<div class="card"><div class="row between mb-12"><h3>Corrective and preventive actions</h3>${button("Start an action", "create", {}, "primary")}</div>
    ${table([["Number", (c) => button(c.capa_no, "view", { id: c.id })], ["Title", (c) => c.title], ["Type", (c) => c.capa_type], ["From", (c) => c.source_no], ["Responsible", (c) => c.owner_name],
      ["Finish by", (c) => date(c.due_date)], ["Actions done", (c) => `${c.actions_done} / ${c.actions_total}`, "num"], ["Status", state]], capas, "None yet. Start one here, or from a non-conformance or a complaint.")}</div>`);
  view.actions = { view: ({ id }) => view.go(capaScreen, id), create: () => startCapa(view, "manual", "", "", "") };
}

export async function capaScreen(view, id) {
  const c = await view.get(`/capas/${id}`);
  const live = c.status !== "closed";
  view.show(html`<div class="card">
      <div class="row between wrap gap-12"><h3>${c.capa_no} · ${c.title}</h3>${state({ ...c, overdue: live && c.due_date < today() })}</div>
      <p class="small">${c.problem}</p>
      <div class="facts">${fact("Type", c.capa_type)}${fact("From", c.source_no)}${fact("Responsible", c.owner_name)}${fact("Finish by", date(c.due_date))}${fact("Started by", c.created_by_name)}</div>
      <div class="actions">${button("← All actions", "back")}${live && button(c.root_cause ? "Change root cause" : "Record root cause", "cause", {}, c.root_cause ? "" : "primary")}
        ${live && button("Add action", "add", {}, c.root_cause && !c.actions.length ? "primary" : "")}${c.status === "verification" && button("Check if it worked", "verify", {}, "primary")}</div></div>
    <div class="card"><h3>Root cause</h3>${c.root_cause ? html`${c.whys.length > 0 && html`<ol class="small" style="padding-left:20px">${c.whys.map((w) => html`<li>${w}</li>`)}</ol>`}<p class="mt-8"><b>${c.root_cause}</b> <span class="muted small">${c.cause_area}</span></p>`
      : html`<p class="muted small">Not found yet. Ask why until the answer is something you can fix.</p>`}</div>
    <div class="card"><h3>Actions</h3>${table([["", (a) => a.seq], ["Action", (a) => html`${a.description}${a.done_note && html`<div class="muted small">${a.done_note}</div>`}`], ["Kind", (a) => a.kind], ["Responsible", (a) => a.owner_name],
      ["By", (a) => html`${date(a.due_date)} ${a.status === "open" && a.due_date < today() ? badge("overdue") : ""}`], ["Status", (a) => (a.status === "open" ? button("Mark done", "done", { id: a.id }) : badge("done"))]], c.actions, "No actions yet.")}</div>
    ${c.verification && html`<div class="card"><h3>${live ? "Last check: it did not work" : "Checked: it worked"}</h3><p class="small">${c.verification}</p><p class="muted small">${c.verified_by_name}, ${when(c.verified_at)}</p></div>`}`);
  const act = (path) => (d) => view.post(path, d).then(view.reload);
  view.actions = {
    back: () => view.go(capasTab),
    cause: () => openForm({
      title: "Root cause", values: { ...c, ...Object.fromEntries(c.whys.map((w, n) => [`why${n}`, w])) },
      fields: [...["Why did it happen?", "Why was that?", "And why was that?", "Why?", "Why?"].map((label, n) => ({ name: `why${n}`, label })),
        { name: "root_cause", label: "Root cause", required: true }, { name: "cause_area", label: "Area", type: "select", required: true, options: AREAS }],
      onSubmit: ({ why0, why1, why2, why3, why4, ...d }) => act(`/capas/${id}/root-cause`)({ ...d, whys: [why0, why1, why2, why3, why4].filter(Boolean) }),
    }),
    add: () => openForm({
      title: "Add action", fields: [{ name: "description", label: "What will be done", required: true }, { name: "kind", label: "Kind", type: "select", required: true, value: c.capa_type, options: KINDS },
        { name: "owner_name", label: "Responsible person", value: c.owner_name }, { name: "due_date", label: "By", type: "date", value: c.due_date }], onSubmit: act(`/capas/${id}/actions`) }),
    done: ({ id: action }) => openForm({ title: "Mark done", submit: "Done", fields: [{ name: "note", label: "What was done", type: "textarea", required: true }], onSubmit: act(`/capa-actions/${action}/done`) }),
    verify: () => openForm({
      title: "Did it work?", submit: "Save", note: "If it did not, say what will be tried next and the record stays open.",
      fields: [{ name: "result", label: "Result", type: "select", required: true, options: [["effective", "Yes, the problem has not come back"], ["not_effective", "No"]] }, { name: "verification", label: "How was this checked", required: true },
        { name: "next_action", label: "If not, the next action" }, { name: "next_due", label: "Next action by", type: "date" }], onSubmit: act(`/capas/${id}/verify`) }),
  };
}
