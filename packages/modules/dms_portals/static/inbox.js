import { badge, button, card, dateTime, empty, html, openForm, sentence, table } from "/js/ui.js";
import { recordPanel } from "./record.js";
import { countUnread } from "./bell.js";

// ── Notices ─────────────────────────────────────────────────────────────
export async function noticesTab(view) {
  const { unread, notifications } = await view.get("/inbox");
  countUnread(unread);
  view.show(card(unread ? `${unread} new` : "Nothing new", notifications.length ? html`<ul class="notices">${notifications.map((n) => html`<li class="${!n.read_at && "unread"}">
      <button type="button" data-act="open" data-args="${JSON.stringify({ id: n.id, link: n.link })}"><b>${n.subject}</b>${n.body && html`<span class="lines">${n.body}</span>`}<span class="muted small">${dateTime(n.created_at)}</span></button></li>`)}</ul>`
    : empty("Approvals, mentions, low stock and answers from customers and suppliers will show up here.", "", "chat"), { actions: unread > 0 && button("Mark all as read", "readAll") }));
  view.actions = {
    open: async ({ id, link }) => {
      await view.post(`/inbox/${id}/read`);
      countUnread();
      if (link && link !== "#/module/inbox") view.navigate(link);
      else await view.reload();
    },
    readAll: () => view.post("/inbox/read").then(view.reload),
  };
}

// ── Conversations on records ────────────────────────────────────────────
export async function conversationsTab(view, args) {
  const { type, id } = args || view.query;
  if (id) return conversationScreen(view, { type, id });
  const { conversations } = await view.get("/conversations");
  view.show(card("Latest notes", table([
    ["About", (c) => button(`${c.record.label} ${c.record.number}`, "open", { type: c.record.type, id: c.record.id })],
    ["Name", (c) => c.record.name], ["Last note", (c) => html`${c.body}<span class="sub">${c.author}, ${dateTime(c.created_at)}</span>`],
  ], conversations, { empty: empty("No notes yet. Pick an order, invoice, item or supplier and write the first one.", button("Write a note", "start", {}, "primary"), "chat"), search: "Find in notes" }),
  { note: "Notes your team wrote on orders, invoices, items and documents. Customers and suppliers never see them.", actions: conversations.length > 0 && button("Write a note", "start", {}, "primary") }));
  view.actions = { open: (r) => view.go(conversationsTab, r), start: () => findRecord(view) };
}

async function conversationScreen(view, { type, id }) {
  view.show(html`<section class="card"><div class="card-head"><h3></h3><div class="actions">${button("All conversations", "back")}${button("Open it", "record")}</div></div><div data-panel><div class="loading"></div></div></section>`);
  const record = await recordPanel(view.root.querySelector("[data-panel]"), type, id);
  view.root.querySelector("h3").textContent = [`${record.label} ${record.number}`, record.name].filter(Boolean).join(" · ");
  view.actions = { back: () => view.go(conversationsTab, {}), record: () => view.navigate(record.link) };
}

async function findRecord(view) {
  const { types } = await view.get("/record-types");
  if (!types.length) throw new Error("There are no records you can write notes on");
  const fill = async (scope) => {
    const value = (name) => scope.querySelector(`[name=${name}]`).value;
    const { records } = await view.get(`/records?${new URLSearchParams({ type: value("type"), q: value("q") })}`);
    scope.querySelector("[name=id]").innerHTML = html`${!records.length && html`<option value="">Nothing found</option>`}${records.map((r) => html`<option value="${r.id}">${r.number}${r.name && `, ${r.name}`}</option>`)}`;
  };
  const dialog = openForm({
    title: "Write a note on", submit: "Go on", values: { type: types[0].type },
    fields: [{ name: "type", label: "Kind", type: "select", required: true, options: types.map((t) => [t.type, t.label]) }, { name: "q", label: "Find", placeholder: "Number or name" }, { name: "id", label: "Record", type: "select", required: true, options: [], wide: true }],
    onChange: (name, scope) => name === "type" && fill(scope),
    onSubmit: async (d) => { await view.go(conversationsTab, d); },
  });
  dialog.querySelector("[name=q]").addEventListener("input", () => fill(dialog));
  await fill(dialog);
}

// ── What I want to hear about ───────────────────────────────────────────
const HOURS = Array.from({ length: 24 }, (_, h) => [h, new Date(2000, 0, 1, h).toLocaleTimeString("en-IN", { hour: "numeric" })]);

export async function preferencesTab(view) {
  const p = await view.get("/preferences");
  view.show(html`<form class="card settings"><h3>Tell me when</h3>
    ${p.notices.map((n) => html`<label class="check"><input type="checkbox" name="${n.event}" ${n.on ? html`checked` : ""}>${n.label}</label>`)}
    <h3 class="mt-16">Summary</h3><p class="muted mb-12">One notice with what is waiting: approvals, late invoices, low stock and documents to renew.</p>
    <div class="fields"><label>How often<select name="digest">${[["off", "Never"], ["daily", "Every day"], ["weekly", "Once a week"]].map(([v, l]) => html`<option value="${v}" ${v === p.digest ? html`selected` : ""}>${l}</option>`)}</select></label>
      <label>From<select name="digest_hour">${HOURS.map(([v, l]) => html`<option value="${v}" ${v === p.digest_hour ? html`selected` : ""}>${l}</option>`)}</select></label></div>
    ${button("Save", "save", {}, "primary")}</form>`);
  const form = view.root.querySelector("form");
  form.onsubmit = (e) => e.preventDefault();
  view.actions = {
    save: async () => {
      await view.put("/preferences", { muted: p.notices.filter((n) => !form[n.event].checked).map((n) => n.event), digest: form.digest.value, digest_hour: Number(form.digest_hour.value) });
      view.toast("Saved");
    },
  };
}

// ── Wording and channels, for administrators ────────────────────────────
const SENT = { not_connected: ["draft", "Not sent, not connected"], waiting: ["pending", "Waiting"], sent: ["completed", "Sent"], failed: ["failed", "Failed"], withdrawn: ["cancelled", "Withdrawn"] };

export async function wordingTab(view) {
  const { notices, channels, outbox } = await view.get("/notice-settings");
  const on = Object.fromEntries(channels.map((c) => [c.channel, c.connected]));
  const ways = (n) => [n.in_app && !n.to_party && "Inbox", n.email && `Email${on.email ? "" : " (not connected)"}`, n.webhook && `Webhook${on.webhook ? "" : " (not connected)"}`].filter(Boolean).join(", ") || "Off";
  view.show(html`${card("Ways to send", table([
      ["Channel", (c) => c.name], ["State", (c) => badge(c.connected ? "active" : "draft", c.connected ? "Connected" : "Not connected")], ["What it needs", (c) => c.how],
    ], [{ name: "Inbox", connected: true, how: "Always on, inside this app." }, ...channels]))}
    ${card("Notices", table([
      ["When", (n) => html`${n.label}${n.to_party && html`<span class="sub">Goes to the customer</span>`}`], ["Sent by", ways], ["Wording", (n) => html`${n.subject}`], ["", (n) => button("Change", "edit", { event: n.event }), "do"],
    ], notices))}
    ${outbox.length > 0 && card("Messages to the outside", table([
      ["Time", (o) => dateTime(o.created_at)], ["To", (o) => o.recipient || sentence(o.channel)], ["Subject", (o) => o.subject], ["State", (o) => html`${badge(...SENT[o.status])}${o.last_error && html`<span class="sub">${o.last_error}</span>`}`],
    ], outbox))}`);
  view.actions = {
    edit: ({ event }) => {
      const n = notices.find((x) => x.event === event);
      const way = (name, label) => ({ name, label: `${label}${on[name] ? "" : " (not connected yet)"}`, type: "checkbox" });
      openForm({
        title: n.label, note: n.places.length ? `Filled in for you: ${n.places.map((p) => `{${p}}`).join(" ")}` : "",
        fields: [{ name: "subject", label: "Subject", required: true, wide: true }, { name: "body", label: "Text", type: "textarea", wide: true }, ...(n.to_party ? [] : [{ name: "in_app", label: "Show in the Inbox", type: "checkbox" }]), way("email", n.to_party ? "Email the customer" : "Email"), way("webhook", "Webhook")],
        values: n, onSubmit: (d) => view.put(`/notice-settings/${event}`, d).then(view.reload),
      });
    },
  };
}
