import { can } from "/js/api.js";
import { button, card, confirmAction, date, dateTime, empty, facts, html, money, openForm, openSheet, qty, rupees, table, today } from "/js/ui.js";
import { contractScreen } from "./contracts.js";
import { assetScreen } from "./equipment.js";
import { JOB_KINDS, PRIORITIES, assetOptions, callLink, customerOptions, dueCell, hours, itemOptions, letterhead, link, mapLink, named, people, reading, statusText, tag, two, unit } from "./shared.js";
import { finishForm, takePhoto, whereAmI } from "./field.js";
import { ticketScreen } from "./tickets.js";

const OPEN = ["open", "assigned", "travelling", "working", "on_hold"];
/** Where to go. The own workshop needs no map. */
const place = (j) => (j.cover === "internal" ? j.site_address : mapLink(j.site_address, j.site_address));
const visitCell = (j) => (j.scheduled_on ? two(html`${date(j.scheduled_on)}${j.scheduled_time && `, ${j.scheduled_time}`}`, j.overdue && html`<span class="late">Overdue</span>`) : j.due_on ? dueCell(j.due_on) : html`<span class="muted">Not planned</span>`);

export async function jobsTab(view, scope = "open") {
  const { jobs } = await view.get(`/jobs?scope=${scope}`);
  view.show(card(scope === "open" ? "Open jobs" : "Finished jobs", table([
    ["Job", (j) => button(j.job_no, "open", { id: j.id })], ["What", (j) => two(j.title, named(JOB_KINDS, j.kind))], ["Equipment", unit], ["Customer", (j) => j.customer_name || html`<span class="muted">Own machine</span>`],
    ["Technician", (j) => j.assigned_name || html`<span class="late">Nobody yet</span>`], scope === "open" ? ["Visit", visitCell] : ["Done", (j) => date(j.completed_at || j.closed_at)], ["Status", (j) => html`${tag(j.status)} ${j.is_stopped && tag("down")}`],
    scope === "open" && can("cmms.write") ? ["", (j) => ["open", "assigned", "on_hold"].includes(j.status) && button(j.assigned_to ? "Replan" : "Plan", "plan", { id: j.id }), "do"] : ["", () => ""],
  ], jobs, { empty: empty(scope === "open" ? "No open jobs. A job opens from a ticket, from a maintenance date, or here." : "No finished jobs yet.", "", "wrench"), search: "Find a job", export: "Jobs" }),
  { actions: html`${scope === "open" && button("Day board", "board")}${button(scope === "open" ? "Show finished" : "Show open", "scope")}${can("cmms.ticket") && button("New job", "create", {}, "primary")}` }));
  view.actions = {
    open: ({ id }) => view.go(jobScreen, id), scope: () => view.go(jobsTab, scope === "open" ? "done" : "open"), board: () => view.go(boardScreen), create: () => newJob(view),
    plan: ({ id }) => planForm(view, jobs.find((j) => j.id === id)),
  };
}

export async function newJob(view, values = {}) {
  const o = await view.get("/options");
  const fromTicket = Boolean(values.ticket_id);
  const units = fromTicket && values.customer_id ? o.assets.filter((a) => a.customer_id === values.customer_id) : o.assets;
  openForm({
    title: fromTicket ? "Send a technician" : "New job", submit: "Open job", values: { kind: "breakdown", priority: "normal", est_minutes: 60, ...values },
    fields: [
      { name: "title", label: "What has to be done", required: true, wide: true }, { name: "asset_id", label: "Equipment", type: "select", options: assetOptions(units), blank: "Not in the list" },
      ...(fromTicket ? [] : [{ name: "customer_id", label: "Customer, if no equipment is chosen", type: "select", options: customerOptions(o) }]),
      { name: "kind", label: "Kind", type: "select", required: true, options: JOB_KINDS }, { name: "priority", label: "Priority", type: "select", required: true, options: PRIORITIES },
      ...(can("cmms.write") || fromTicket ? [{ name: "assigned_to", label: "Technician", type: "select", options: people(o.technicians), blank: "Choose later" }, { name: "scheduled_on", label: "Visit on", type: "date" }, { name: "scheduled_time", label: "At", type: "time" }] : []),
      { name: "est_minutes", label: "Time needed, in minutes", type: "number" }, { name: "is_stopped", label: "The machine has stopped", type: "checkbox" }, { name: "description", label: "Details for the technician", type: "textarea", wide: true }],
    onSubmit: async (d) => {
      const job = await view.post("/jobs", { ticket_id: values.ticket_id, customer_name: values.customer_name, ...d });
      view.toast(`${job.job_no} opened`);
      view.jump("jobs", jobScreen, job.id);
    },
  });
}

async function planForm(view, job, done = view.reload) {
  const o = await view.get("/options");
  openForm({
    title: `Plan ${job.job_no}`, note: [job.title, job.customer_name, `about ${hours(job.est_minutes)}`].filter(Boolean).join(" · "), values: { ...job, scheduled_on: job.scheduled_on && job.scheduled_on >= today() ? job.scheduled_on : today() },
    fields: [{ name: "assigned_to", label: "Technician", type: "select", options: people(o.technicians), blank: "Nobody yet" }, { name: "scheduled_on", label: "Visit on", type: "date" }, { name: "scheduled_time", label: "At", type: "time" }, { name: "priority", label: "Priority", type: "select", required: true, options: PRIORITIES }],
    onSubmit: (d) => view.post(`/jobs/${job.id}/assign`, d).then(done),
  });
}

export async function boardScreen(view, day = today()) {
  const b = await view.get(`/board?day=${day}`);
  const tile = (j) => html`<article><div class="row between gap-6"><b>${j.scheduled_time || "Any time"}</b>${tag(j.status)}</div><div class="mt-8">${j.title}</div><div class="muted small">${[j.customer_name || j.asset_name, hours(j.est_minutes)].filter(Boolean).join(" · ")}</div>
    <div class="actions mt-8">${button("Open", "open", { id: j.id })}${can("cmms.write") && ["open", "assigned", "on_hold"].includes(j.status) && button(j.assigned_to ? "Move" : "Give", "plan", { id: j.id })}</div></article>`;
  const move = (n) => { const d = new Date(`${day}T12:00:00`); d.setDate(d.getDate() + n); return d.toLocaleDateString("en-CA"); };
  view.show(card(date(day), html`<div class="board">
      <section><h4>Nobody yet <span>${b.unassigned.length}</span></h4>${b.unassigned.map(tile)}</section>
      ${b.people.map((p) => html`<section><h4>${p.name} <span>${p.jobs.length ? hours(p.minutes) : "free"}</span></h4>${p.jobs.map(tile)}</section>`)}</div>
      ${!b.people.length && html`<p class="muted mt-12">No technicians yet. Under Settings, add a user with the ServiceTechnician role.</p>`}`,
  { note: "Who is doing what", actions: html`${button("← All jobs", "back")}${button("Earlier", "day", { to: move(-1) })}${day !== today() && button("Today", "day", { to: today() })}${button("Later", "day", { to: move(1) })}` }));
  const all = [...b.unassigned, ...b.people.flatMap((p) => p.jobs)];
  view.actions = { back: () => view.go(jobsTab), day: ({ to }) => view.go(boardScreen, to), open: ({ id }) => view.go(jobScreen, id), plan: ({ id }) => planForm(view, { ...all.find((j) => j.id === id), scheduled_on: day }) };
}

/** The technician's phone: today's work as large cards. */
export async function myJobsTab(view) {
  const { jobs, free } = await view.get("/my-jobs");
  const tile = (j) => html`<div class="job ${["working", "travelling"].includes(j.status) && "is-running"}">
    <div class="row between gap-6"><span class="muted">${j.job_no}${j.scheduled_on && ` · ${j.scheduled_on === today() ? "Today" : date(j.scheduled_on)}`}${j.scheduled_time && ` ${j.scheduled_time}`}</span>${tag(j.status)}</div>
    <h4>${j.title}</h4><div>${[j.asset_name, j.customer_name].filter(Boolean).join(" · ")}</div>
    ${j.site_address && html`<div>${place(j)}</div>`}${j.contact_phone && html`<div>${j.contact_name} ${callLink(j.contact_phone)}</div>`}
    <div class="actions">${button(j.status === "working" ? "Continue" : "Open", "open", { id: j.id }, "primary")}</div></div>`;
  view.show(html`${jobs.length ? html`<div class="kiosk">${jobs.map(tile)}</div>` : card("My jobs", empty("You have no open jobs.", "", "check"))}
    ${free.length > 0 && html`<h3 class="mt-16 mb-12">Free to take</h3><div class="kiosk">${free.map(tile)}</div>`}`);
  view.actions = { open: ({ id }) => view.go(jobScreen, id) };
}

export async function jobScreen(view, id) {
  const j = await view.get(`/jobs/${id}`);
  const open = OPEN.includes(j.status);
  const works = open && can("cmms.work");
  const total = j.charges.labour + j.charges.visit + j.charges.parts;
  const costs = "parts_cost" in j;
  view.show(html`<div class="grid-main"><div>
    ${card(j.title, html`
      <div class="actions mb-12">${tag(j.status)}${tag(j.priority)}${tag(j.cover)}${j.is_stopped && tag("down")}</div>
      ${j.hold_reason && html`<div class="note">${j.hold_reason}</div>`}
      ${j.description && html`<p class="mb-12" style="white-space:pre-line">${j.description}</p>`}
      ${j.work_done && html`<p><b>Work done:</b> ${j.work_done}</p>`}${j.cause && html`<p><b>Cause:</b> ${j.cause}</p>`}
      <div class="actions mt-12">
        ${works && ["open", "assigned", "on_hold"].includes(j.status) && j.cover !== "internal" && button("Start travel", "travel")}
        ${works && j.status !== "working" && button(j.cover === "internal" ? "Start work" : "I have arrived", "arrive", {}, "primary")}
        ${works && j.status === "working" && button("Finish job", "finish", {}, "primary")}
        ${works && ["working", "travelling"].includes(j.status) && button("Put on hold", "hold")}
        ${works && j.status !== "working" && can("cmms.write") && button("Finish without a visit", "finish")}
        ${["open", "assigned", "on_hold"].includes(j.status) && can("cmms.write") && button("Plan", "plan")}
        ${j.status === "completed" && can("cmms.approve") && total > 0 && j.customer_id && button("Bill and close", "bill", {}, "primary")}
        ${j.status === "completed" && can("cmms.approve") && button(total > 0 ? "Close without a bill" : "Approve and close", "close", {}, total > 0 && j.customer_id ? "" : "primary")}
        ${j.status === "completed" && can("cmms.approve") && button("Send back", "sendBack")}
        ${["completed", "closed"].includes(j.status) && button("Service report", "print")}
        ${open && can("cmms.write") && button("Cancel job", "cancel")}</div>`,
    { note: `${j.job_no} · ${named(JOB_KINDS, j.kind)} · opened ${dateTime(j.created_at)}`, actions: button("← Back", "back") })}
    ${j.checklist.length > 0 && card("Checklist", html`${j.checklist.map((c, n) => html`<div class="row between gap-12 wrap" data-check="${n}" style="padding:9px 0;border-top:1px solid var(--border)"><span style="flex:1 1 180px">${c.text}</span>${works
      ? html`<select aria-label="Result for ${c.text}" style="width:auto;margin:0">${[["", "Not checked"], ["ok", "OK"], ["not_ok", "Problem"], ["na", "Does not apply"]].map(([v, label]) => html`<option value="${v}" ${v === c.result && html`selected`}>${label}</option>`)}</select><input aria-label="Note for ${c.text}" placeholder="Note" value="${c.note}" style="flex:1 1 140px;width:auto;margin:0">`
      : html`<span>${c.result === "not_ok" ? html`<span class="late">Problem</span>` : c.result === "ok" ? "OK" : c.result === "na" ? "Does not apply" : "Not checked"}${c.note && ` · ${c.note}`}</span>`}</div>`)}
      ${!open && j.asset_id && can("cmms.ticket") && j.checklist.some((c) => c.result === "not_ok") && html`<div class="actions mt-12">${button("Open a repair for the problems", "followUp")}</div>`}`, { actions: works && button("Save checklist", "saveChecks") })}
    ${card("Spare parts", table([["Part", (p) => two(p.item_name, [p.sku, p.batch_no && `batch ${p.batch_no}`, p.serial_no && `serial ${p.serial_no}`].filter(Boolean).join(" · "))], ["Used", (p) => `${qty(p.qty_used)} ${p.uom}`, "num"], ...(costs ? [["Cost", (p) => money(p.cost), "num"]] : []),
      ["Customer pays", (p) => (p.chargeable ? money(p.qty_used * p.unit_price) : "Free"), "num"], ["", (p) => works && p.qty_used > 0 && button("Return", "giveBack", { id: p.id }), "do"]], j.parts, "None used."), { actions: works && button("Add spare part", "part") })}
    ${(j.photos.length > 0 || works) && card("Photos", html`<div class="actions" data-photos>${j.photos.map((p) => html`<button type="button" class="btn" data-act="photo" data-args="${JSON.stringify({ id: p.id })}" style="padding:0;overflow:hidden;width:110px;height:110px" aria-label="${p.caption || "Open photo"}"><img alt="" data-photo="${p.id}" style="width:100%;height:100%;object-fit:cover"></button>`)}</div>${!j.photos.length && html`<p class="muted">No photos yet.</p>`}`, { actions: works && button("Add photo", "addPhoto") })}</div>
  <div>${card("Details", facts([["Equipment", j.asset_id && link(j.asset_name, "asset")], ["Serial", j.serial_no], ["Customer", j.customer_name], ["Contact", j.contact_name], ["Phone", callLink(j.contact_phone)], ["Address", j.site_address && place(j)],
      ["Technician", j.assigned_name || "Nobody yet"], ["Visit", j.scheduled_on && `${date(j.scheduled_on)}${j.scheduled_time ? `, ${j.scheduled_time}` : ""}`], ["Due", date(j.due_on)], ["Ticket", j.ticket_id && link(j.ticket_no, "ticket")], ["Contract", j.contract_id && link(j.contract_no, "contract")],
      ["Stopped for", j.downtime_minutes ? hours(j.downtime_minutes) : ""], ["Bill", j.invoice_no]]))}
    ${j.points.length > 0 && card("Readings", table([["Reading", (p) => two(p.name, p.last_read_at && dateTime(p.last_read_at))], ["Last", (p) => (p.last_value === null ? "–" : reading(p.last_value, p.unit)), "num"], ["", (p) => works && button("Enter", "read", { id: p.id }), "do"]], j.points))}
    ${j.visits.length > 0 && card("Visits", table([["Who", (v) => v.user_name], ["Arrived", (v) => (v.check_in_at ? two(dateTime(v.check_in_at), v.check_in_place && mapLink(v.check_in_place, "Map")) : "On the way")], ["Time", (v) => (v.check_out_at ? hours(v.minutes) : "running"), "num"]], j.visits))}
    ${(j.signed_by || j.unsigned_reason) && card("Sign-off", html`${j.signature_key && html`<img data-signature alt="Signature of ${j.signed_by}" style="max-width:260px;width:100%;background:#fff;border:1px solid var(--border);border-radius:8px">`}<p>${j.signed_by || `Not signed: ${j.unsigned_reason}`}</p><p class="muted small">${dateTime(j.completed_at)}</p>`)}
    ${costs && (j.parts_cost > 0 || j.labour_cost > 0) && card("What it cost you", facts([["Spare parts", money(j.parts_cost)], ["Labour", money(j.labour_cost)], ["Time", hours(j.labour_minutes)]]))}</div></div>`);
  const pictures = {};
  for (const p of j.photos) view.get(`/photos/${p.id}`).then((photo) => { pictures[p.id] = photo.image; const el = view.root.querySelector(`[data-photo="${p.id}"]`); if (el) el.src = photo.image; }).catch(() => {});
  const signature = j.signature_key ? view.maybe(`/jobs/${id}/signature`) : Promise.resolve(null);
  signature.then((s) => { const el = view.root.querySelector("[data-signature]"); if (el && s) el.src = s.image; });
  const checks = () => [...view.root.querySelectorAll("[data-check]")].map((row) => ({ result: row.querySelector("select").value, note: row.querySelector("input").value }));
  const saveChecks = async () => { if (works && j.checklist.length) await view.post(`/jobs/${id}/checklist`, { checklist: checks() }); };
  const send = (path, body) => view.post(`/jobs/${id}/${path}`, body).then(view.reload);
  const why = (title, note, path, submit) => openForm({ title, note, submit, fields: [{ name: "reason", label: "Reason", required: true, wide: true }], onSubmit: async (d) => { await saveChecks(); await send(path, d); } });
  view.actions = {
    back: () => (can("cmms.write") || can("cmms.ticket") ? view.jump("jobs", jobsTab) : view.jump("my-jobs", myJobsTab)),
    asset: () => view.jump("equipment", assetScreen, j.asset_id), ticket: () => view.jump("tickets", ticketScreen, j.ticket_id), contract: () => view.jump("contracts", contractScreen, j.contract_id),
    plan: () => planForm(view, j), travel: async () => { await saveChecks(); await send("travel"); },
    arrive: async () => { await saveChecks(); await send("check-in", j.cover === "internal" ? {} : await whereAmI()); },
    hold: () => why("Put the job on hold", "The time so far is kept. Start again when you are back.", "hold", "Put on hold"),
    cancel: () => why(`Cancel ${j.job_no}?`, "Return its spare parts first.", "cancel", "Cancel job"),
    sendBack: () => why("Send the job back", "It opens again for the technician, and needs a new sign-off.", "send-back", "Send back"),
    saveChecks: async () => { await saveChecks(); view.toast("Checklist saved"); },
    finish: async () => { await saveChecks(); finishForm(view, j); },
    followUp: () => newJob(view, { asset_id: j.asset_id, title: "Repair after inspection", description: j.checklist.filter((c) => c.result === "not_ok").map((c) => `${c.text}${c.note ? `: ${c.note}` : ""}`).join("\n") }),
    part: async () => {
      await saveChecks();
      const o = await view.get("/options");
      const pick = (d) => o.items.find((i) => i.id === d.item_id);
      openForm({
        title: "Add a spare part", note: "It leaves the store now.", submit: "Take from store",
        fields: [{ name: "item_id", label: "Part", type: "select", required: true, wide: true, options: o.items.filter((i) => i.available > 0).map((i) => [i.id, `${i.name} · ${i.sku} (${qty(i.available)} ${i.uom})`]) }, { name: "qty", label: "Quantity", type: "number", required: true, value: 1 },
          { name: "warehouse_id", label: "Store", type: "select", required: true, value: (o.stores.find((s) => s.code === "MAIN") || o.stores[0])?.id, options: o.stores.map((s) => [s.id, s.name]) },
          { name: "serial_no", label: "Serial number", help: "Only for parts tracked by serial" }, { name: "batch_no", label: "Batch", help: "Left empty, the oldest batch is used" }],
        live: (d) => pick(d) && (j.cover === "none" ? html`Customer pays <b>${rupees(pick(d).selling_price * (d.qty || 0))}</b>` : j.cover === "labour_only" ? html`Parts are charged: <b>${rupees(pick(d).selling_price * (d.qty || 0))}</b>` : "Free for the customer"),
        onSubmit: (d) => send("parts", d),
      });
    },
    giveBack: ({ id: partId }) => { const p = j.parts.find((x) => x.id === partId); openForm({ title: `Return ${p.item_name}`, submit: "Put back in store", fields: [{ name: "qty", label: `Quantity, out of ${qty(p.qty_used)}`, type: "number", required: true, value: p.qty_used }], onSubmit: (d) => view.post(`/job-parts/${partId}/return`, d).then(view.reload) }); },
    read: ({ id: point }) => { const p = j.points.find((x) => x.id === point); openForm({ title: p.name, submit: "Save reading", fields: [{ name: "value", label: `Reading${p.unit ? ` in ${p.unit}` : ""}`, type: "number", signed: true, required: true, help: p.last_value === null ? "" : `Last time ${reading(p.last_value, p.unit)}` }], onSubmit: async (d) => { await saveChecks(); await send("readings", { ...d, point_id: point }); } }); },
    addPhoto: async () => { const image = await takePhoto(); if (image) { await saveChecks(); await send("photos", { image }); } },
    photo: ({ id: photo }) => pictures[photo] && openSheet(html`<img alt="Photo from ${j.job_no}" src="${pictures[photo]}" style="max-width:100%">`),
    close: () => confirmAction(`Close ${j.job_no}?`, total > 0 ? `The customer will not be billed the ${rupees(total)} this job adds up to.` : "This finishes the job.", "Close job", () => send("close", {})),
    bill: () => openForm({
      title: `Bill ${j.customer_name}`, submit: "Create the bill", note: "Change an amount if you agreed on another. GST is added.",
      fields: [{ name: "labour", label: `Labour, ${hours(j.labour_minutes)}`, type: "number", value: j.charges.labour }, { name: "visit", label: "Visit charge", type: "number", value: j.charges.visit }],
      live: (d) => html`Before GST <b>${money(Number(d.labour || 0) + Number(d.visit || 0) + j.charges.parts)}</b>${j.charges.parts > 0 && html`<div class="muted small">with ${money(j.charges.parts)} of parts</div>`}`,
      onSubmit: async (d) => { const done = await view.post(`/jobs/${id}/close`, { bill: true, labour: d.labour || 0, visit: d.visit || 0 }); view.toast(`Bill ${done.invoice_no} created`); view.reload(); },
    }),
    print: async () => printReport(j, await signature, view),
  };
}

async function printReport(j, signature, view) {
  const { company } = await view.api("/api/v1/core/bootstrap");
  const line = ([label, value]) => value && html`<tr><td style="width:32%"><b>${label}</b></td><td>${value}</td></tr>`;
  openSheet(html`${letterhead(company, "Service report", j.job_no, date(j.completed_at))}
    <table class="mt-12"><tbody>${[["Customer", j.customer_name], ["Address", j.site_address], ["Contact", [j.contact_name, j.contact_phone].filter(Boolean).join(", ")], ["Equipment", [j.asset_name, j.serial_no && `serial ${j.serial_no}`].filter(Boolean).join(", ")], ["Reported problem", j.title], ["Cause found", j.cause], ["Work done", j.work_done], ["Technician", j.assigned_name], ["Time on site", j.labour_minutes ? hours(j.labour_minutes) : ""], ["Covered by", statusText(j.cover)]].map(line)}</tbody></table>
    ${j.checklist.length > 0 && html`<table class="mt-16"><thead><tr><th>Check</th><th>Result</th><th>Note</th></tr></thead><tbody>${j.checklist.map((c) => html`<tr><td>${c.text}</td><td>${{ ok: "OK", not_ok: "Problem", na: "Does not apply" }[c.result] || ""}</td><td>${c.note}</td></tr>`)}</tbody></table>`}
    ${j.parts.some((p) => p.qty_used > 0) && html`<table class="mt-16"><thead><tr><th>Spare part</th><th class="num">Quantity</th></tr></thead><tbody>${j.parts.filter((p) => p.qty_used > 0).map((p) => html`<tr><td>${p.item_name}</td><td class="num">${qty(p.qty_used)} ${p.uom}</td></tr>`)}</tbody></table>`}
    <div class="mt-16">${signature ? html`<img alt="Signature" src="${signature.image}" style="max-width:220px"><div>Accepted by ${j.signed_by}</div>` : html`<div>${j.unsigned_reason && `Not signed: ${j.unsigned_reason}`}</div>`}</div>`);
}
