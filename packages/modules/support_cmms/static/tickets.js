import { can } from "/js/api.js";
import { badge, button, card, dateTime, empty, facts, html, openForm, table } from "/js/ui.js";
import { articleForm, articleScreen } from "./articles.js";
import { assetScreen } from "./equipment.js";
import { jobScreen, newJob } from "./jobs.js";
import { CATEGORIES, CHANNELS, PRIORITIES, assetOptions, callLink, coverText, customerOptions, link, named, people, promise, tag, timeLeft, two, whatsApp } from "./shared.js";

export async function ticketsTab(view, scope = "open") {
  const { tickets } = await view.get(`/tickets?scope=${scope}`);
  view.show(card(scope === "open" ? "Open tickets" : "Finished tickets", table([
    ["Ticket", (t) => button(t.ticket_no, "open", { id: t.id })],
    ["Problem", (t) => two(t.subject, [t.asset_name, named(CATEGORIES, t.category)].filter(Boolean).join(" · "))],
    ["Customer", (t) => two(t.customer_name, t.contact_name !== t.customer_name && t.contact_name)],
    ["Priority", (t) => tag(t.priority)], ["Status", (t) => tag(t.status)], [scope === "open" ? "Time" : "Promise", promise],
    ["With", (t) => t.assigned_name || html`<span class="late">Nobody yet</span>`],
  ], tickets, {
    empty: empty(scope === "open" ? "No open tickets. Log one when a customer calls, writes or walks in." : "No finished tickets yet.", "", "chat"), search: "Find a ticket", export: "Tickets",
  }), { actions: html`${button(scope === "open" ? "Show finished" : "Show open", "scope")}${can("cmms.ticket") && button("Paste an email or chat", "paste")}${can("cmms.ticket") && button("New ticket", "create", {}, "primary")}` }));
  view.actions = {
    open: ({ id }) => view.go(ticketScreen, id), scope: () => view.go(ticketsTab, scope === "open" ? "done" : "open"), create: () => newTicket(view),
    paste: () => openForm({
      title: "Make a ticket from a message", note: "Copy the customer's email or WhatsApp here. The customer is found by email or phone. If the subject carries a ticket number of theirs, the message joins that ticket.", submit: "Make ticket",
      fields: [
        { name: "channel", label: "It came by", type: "select", required: true, value: "email", options: [["email", "Email"], ["chat", "WhatsApp or chat"]] }, { name: "from_name", label: "From" },
        { name: "from_email", label: "Email", type: "email" }, { name: "from_phone", label: "Phone", type: "tel" }, { name: "subject", label: "Subject", wide: true }, { name: "body", label: "Message", type: "textarea", required: true, wide: true }],
      onSubmit: async (d) => {
        const { ticket, result } = await view.post("/tickets/from-message", d);
        view.toast(result === "added" ? `Added to ${ticket.ticket_no}` : `${ticket.ticket_no} created`);
        view.go(ticketScreen, ticket.id);
      },
    }),
  };
}

export async function newTicket(view, values = {}) {
  const o = await view.get("/options");
  openForm({
    title: "New ticket", submit: "Create ticket", values: { channel: "phone", category: "breakdown", priority: "normal", ...values },
    fields: [
      { name: "subject", label: "What is the problem?", required: true, wide: true, placeholder: "Pump is leaking at the shaft" },
      { name: "customer_id", label: "Customer", type: "select", options: customerOptions(o), blank: "Not in the list" }, { name: "asset_id", label: "Unit", type: "select", options: assetOptions(o.assets), blank: "Not known yet" },
      { name: "customer_name", label: "Name, if not in the list" }, { name: "contact_name", label: "Who reported it" }, { name: "contact_phone", label: "Their phone", type: "tel" },
      { name: "channel", label: "How it came in", type: "select", required: true, options: CHANNELS }, { name: "category", label: "Type", type: "select", required: true, options: CATEGORIES },
      { name: "priority", label: "Priority", type: "select", required: true, options: PRIORITIES }, { name: "assigned_to", label: "Give to", type: "select", options: people(o.agents), blank: "Nobody yet" },
      { name: "description", label: "Details", type: "textarea", wide: true }],
    onChange: (name, form) => {
      const pick = form.querySelector("[name=customer_id]");
      const box = form.querySelector("[name=asset_id]");
      if (name === "asset_id" && box.value) pick.value = o.assets.find((a) => a.id === box.value).customer_id || "";
      if (name === "customer_id") {
        const own = pick.value ? o.assets.filter((a) => a.customer_id === pick.value) : o.assets;
        box.innerHTML = html`<option value="">Not known yet</option>${assetOptions(own).map(([v, label]) => html`<option value="${v}">${label}</option>`)}`;
        form.querySelector("[name=contact_phone]").value ||= o.customers.find((c) => c.id === pick.value)?.phone || "";
      }
    },
    onSubmit: async (d) => {
      const t = await view.post("/tickets", d);
      view.toast(`${t.ticket_no} created`);
      view.jump("tickets", ticketScreen, t.id);
    },
  });
}

const KINDS = { incoming: "Customer", reply: "Reply", note: "Staff note", event: "" };

export async function ticketScreen(view, id) {
  const t = await view.get(`/tickets/${id}`);
  const live = !["resolved", "closed"].includes(t.status);
  const writes = can("cmms.ticket");
  const sent = t.jobs.some((j) => !["completed", "closed", "cancelled"].includes(j.status));
  const greeting = (body) => `Hello${t.contact_name ? ` ${t.contact_name}` : ""},\n${body}\n\nTicket ${t.ticket_no}: ${t.subject}`;
  view.show(html`<div class="grid-main"><div>
    ${card(t.subject, html`
      <div class="actions mb-12">${tag(t.priority)}${tag(t.status)}${t.escalations.length > 0 && badge("overdue", "Escalated")}</div>
      ${t.description && html`<p class="mb-12" style="white-space:pre-line">${t.description}</p>`}
      ${t.resolution && !live && html`<p class="mb-12"><b>How it was solved:</b> ${t.resolution}</p>`}
      ${writes && html`<div class="actions">
        ${live && button(sent ? "Send another technician" : "Send a technician", "job", {}, sent ? "" : "primary")}
        ${live && button("Mark as solved", "resolve")}
        ${t.status === "waiting" && button("Customer has answered", "resume")}
        ${t.status === "resolved" && button("Close with rating", "close", {}, "primary")}
        ${!live && button("Reopen", "reopen")}
        ${!live && button("Write a help article", "article")}</div>`}`, { note: html`${t.ticket_no} · ${named(CHANNELS, t.channel)} · ${dateTime(t.created_at)}`, actions: button("← All tickets", "back") })}
    ${card("Conversation", html`
      ${t.messages.length ? html`<ul class="todo">${t.messages.map((m) => html`<li><div class="what">
        <div class="muted small">${KINDS[m.kind] && html`<b>${KINDS[m.kind]}</b> · `}${m.author_name} · ${dateTime(m.created_at)}</div>
        <div class="${m.kind === "event" && "muted"}" style="white-space:pre-line">${m.body}</div></div>
        ${m.kind === "reply" && html`<div class="actions">${whatsApp(t.contact_phone, greeting(m.body))}${t.contact_email && html`<a class="btn sm" href="mailto:${encodeURIComponent(t.contact_email)}?subject=${encodeURIComponent(`[${t.ticket_no}] ${t.subject}`)}&body=${encodeURIComponent(greeting(m.body))}">Send by email</a>`}</div>`}</li>`)}</ul>` : html`<p class="muted">Nothing written yet.</p>`}
      ${writes && t.status !== "closed" && html`<div class="mt-16"><label>Write a message<textarea data-body placeholder="Our technician can come tomorrow at 11."></textarea><span class="help">The message is saved here first. Then send it with the WhatsApp or email button beside it, because automatic sending is not connected.</span></label>
        <div class="actions">${button("Save reply", "reply")}${live && button("Save, and wait for their answer", "ask")}${button("Save as staff note", "note")}</div></div>`}`)}</div>
    <div>${card("Details", html`${facts([
      [t.first_response_at ? "Fix by" : "Answer by", live && t.clocks.resolve !== "paused" ? two(dateTime(t.first_response_at ? t.resolve_due : t.respond_due), timeLeft(t.first_response_at ? t.resolve_due : t.respond_due)) : promise(t)],
      ["Customer", t.customer_name], ["Reported by", t.contact_name], ["Phone", callLink(t.contact_phone)], ["Email", t.contact_email], ["With", t.assigned_name || "Nobody yet"],
      ["Type", named(CATEGORIES, t.category)], ["Service promise", t.policy_name], ["Reopened", t.reopened ? `${t.reopened} times` : ""], ["Rating", t.rating ? `${t.rating} out of 5` : ""]])}
      ${writes && t.status !== "closed" && html`<div class="actions mt-12">${button("Change", "edit")}</div>`}`)}
      ${t.asset && card("Equipment", html`<p>${link(t.asset.name, "asset", { id: t.asset.id })}</p><p class="muted small mt-8">${[t.asset.serial_no && `Serial ${t.asset.serial_no}`, t.asset.asset_no].filter(Boolean).join(" · ")}</p><div class="mt-8">${tag(t.asset.cover.kind)}</div><p class="small mt-8">${coverText(t.asset.cover)}</p>`)}
      ${t.jobs.length > 0 && card("Jobs", table([["Job", (j) => button(j.job_no, "open", { id: j.id })], ["Technician", (j) => j.assigned_name || "Nobody yet"], ["Status", (j) => tag(j.status)]], t.jobs))}
      ${live && t.articles.length > 0 && card("This may help", html`<ul class="todo">${t.articles.map((a) => html`<li><div class="what"><b>${a.title}</b></div>${button("Read", "read", { id: a.id })}</li>`)}</ul>`)}</div></div>`);
  const write = (extra) => async () => {
    const box = view.root.querySelector("[data-body]");
    if (!box.value.trim()) { box.focus(); throw new Error("Write the message first"); }
    await view.post(`/tickets/${id}/messages`, { body: box.value, ...extra });
    view.reload();
  };
  const status = (title, note, value, submit) => openForm({ title, note, submit, fields: [{ name: "reason", label: "Reason", wide: true, required: value === "reopen" }],
    onSubmit: (d) => view.post(`/tickets/${id}/status`, { status: "in_progress", ...d }).then(view.reload) });
  view.actions = {
    back: () => view.go(ticketsTab), reply: write({}), ask: write({ wait: true }), note: write({ internal: true }),
    open: ({ id: job }) => view.jump("jobs", jobScreen, job), asset: ({ id: a }) => view.jump("equipment", assetScreen, a), read: ({ id: a }) => view.jump("articles", articleScreen, a),
    job: () => newJob(view, { ticket_id: id, title: t.subject, asset_id: t.asset_id, priority: t.priority, kind: t.category === "installation" ? "installation" : "breakdown", customer_id: t.customer_id, customer_name: t.customer_name }),
    resume: () => view.post(`/tickets/${id}/status`, { status: "in_progress" }).then(view.reload),
    reopen: () => status(`Reopen ${t.ticket_no}?`, "The time to fix it starts running again.", "reopen", "Reopen"),
    article: () => articleForm(view, { title: t.subject, body: t.resolution, item_id: t.asset?.item_id }, null, id),
    resolve: () => openForm({ title: "Mark as solved", submit: "Mark as solved", fields: [{ name: "resolution", label: "How was it solved?", type: "textarea", required: true, wide: true }], onSubmit: (d) => view.post(`/tickets/${id}/resolve`, d).then(view.reload) }),
    close: () => openForm({ title: `Close ${t.ticket_no}`, note: "Ask the customer how satisfied they are.", submit: "Close ticket",
      fields: [{ name: "rating", label: "Their rating", type: "select", blank: "Not asked", options: [[5, "5, very happy"], [4, "4"], [3, "3"], [2, "2"], [1, "1, unhappy"]] }], onSubmit: (d) => view.post(`/tickets/${id}/close`, d).then(view.reload) }),
    edit: async () => {
      const o = await view.get("/options");
      openForm({
        title: `Change ${t.ticket_no}`, values: t,
        fields: [{ name: "assigned_to", label: "Give to", type: "select", options: people(o.agents), blank: "Nobody" }, { name: "priority", label: "Priority", type: "select", required: true, options: PRIORITIES, help: "The promised times are counted again" },
          { name: "category", label: "Type", type: "select", required: true, options: CATEGORIES }, { name: "asset_id", label: "Unit", type: "select", options: assetOptions(o.assets.filter((a) => !t.customer_id || a.customer_id === t.customer_id)), blank: "Not known yet" }],
        onSubmit: (d) => view.put(`/tickets/${id}`, { assigned_to: "", ...d }).then(view.reload),
      });
    },
  };
}
