import { can } from "/js/api.js";
import { whatsApp } from "/js/india.js";
import { badge, button, card, dateTime, html, icon, openForm, table } from "/js/ui.js";
import { list, writes } from "./shared.js";

const WHO = { production: "factory", stores: "box", purchase: "counter", people: "users", quality: "check", accounts: "wallet", sales: "sales", worker: "users", supplier: "truck", customer: "chat" };
const names = (m) => m.to_name || "Nobody yet";
const mailTo = (m) => `mailto:${m.emails.map(encodeURIComponent).join(",")}?${new URLSearchParams({ subject: m.subject, body: m.body }).toString().replace(/\+/g, "%20")}`;

/** Where a message has got to, in words. */
function where(m, mail) {
  if (m.state === "draft") return !m.outside ? badge("draft", "Goes when you approve") : badge("draft", m.by_itself ? (m.held ? "After the purchase is approved" : "Goes when you approve") : "Waits for you to send it");
  if (m.state === "held") return badge("pending", `Waits until ${m.po_no} is approved`);
  if (m.state === "sent") return badge("delivered", "Emailed");
  if (m.state === "going") return badge("in_progress", "Going out");
  if (m.state === "failed") return badge("failed", "Email failed");
  if (m.state === "by_hand") return badge("completed", "Told another way");
  if (m.state === "withdrawn") return badge("cancelled", "Withdrawn, never sent");
  if (!m.outside && !m.told && !m.emails.length) return badge("draft", m.team === "worker" ? "No login or work email to reach them" : "Nobody to tell yet");
  return m.outside || !m.told ? badge("pending", "Ready to send") : badge("completed", "In the Inbox");
}

function under(m, mail) {
  if (m.state === "failed") return m.problem;
  if (m.sent_at) return dateTime(m.sent_at);
  if (m.state === "ready" && !m.outside && m.told && m.emails.length && !mail.connected) return "Email ready to send";
  return "";
}

const row = (m, n, mail, drafts) => html`<li class="is-info"><span class="mark">${icon(WHO[m.team])}</span>
  <div class="what"><b>${m.team === "worker" ? m.to_name : m.label}</b>${m.team !== "worker" && html` <span class="muted">${names(m)}</span>`}<span class="sub">${m.subject}</span><span class="sub">${where(m, mail)} ${under(m, mail)}</span></div>
  <div class="actions">${button("Read", "readMessage", { n })}${!drafts && writes() && ["ready", "failed"].includes(m.state) && (m.outside || !m.told || mail.connected) && button(m.state === "failed" ? "Try again" : "Send", "sendMessage", { n }, m.outside ? "primary" : "")}</div></li>`;

export function messagesCard(o) {
  if (!o.messages.length) return "";
  const drafts = o.messages[0].state === "draft";
  const { mail } = o;
  const left = o.messages.filter((m) => m.outside && m.state === "ready").length;
  const note = drafts ? "Each one gets only their own part, in the Inbox and by email. Nothing goes out before you approve." : left ? `${left} ${left === 1 ? "message" : "messages"} to people outside the company ${left === 1 ? "waits" : "wait"} for you to press Send.` : "Each one got only their own part.";
  return card(drafts ? "Who is told when you approve" : "Who was told", html`
    ${!mail.connected && html`<div class="note">No email account is connected, so emails are written and kept ready here, and staff read theirs in the Inbox. ${can("dms.admin") ? html`<a href="#/module/inbox/email">Connect one</a>` : "An administrator can connect one."}</div>`}
    ${list(o.messages.map((m, n) => row(m, n, mail, drafts)))}`, { note, actions: can("po_automation.limits") && html`<a class="btn sm" href="#/module/po_automation/teams">Change who is told</a>` });
}

export const messageActions = (view, o) => ({
  readMessage: ({ n }) => readForm(view, o, o.messages[n]),
  sendMessage: ({ n }) => sendForm(view, o, o.messages[n]),
});

function readForm(view, o, m) {
  const phone = whatsApp(m.phone, `${m.subject}\n\n${m.body}`);
  const open = m.state !== "draft" && ["ready", "failed"].includes(m.state) && writes();
  const dialog = openForm({
    title: m.subject, submit: "Close",
    note: html`To ${names(m)}${m.emails.length > 0 && html`<br>${m.emails.join(", ")}`}<span class="preview-text">${`\n\n${m.body}`}</span>
      ${open && html`<span class="row gap-6 wrap mt-12">${m.emails.length > 0 && html`<a class="btn sm" href="${mailTo(m)}">Open in your mail program</a>`}${phone && html`<a class="btn sm" href="${phone}" target="_blank" rel="noopener">Open in WhatsApp</a>`}</span>`}`,
    fields: open && m.state === "ready" && m.outside ? [{ name: "told", label: "I have told them myself", type: "checkbox", wide: true }] : [],
    onSubmit: async ({ told }) => { if (told) { await view.post(`/orders/${o.id}/messages/told`, { message_id: m.id }); await view.reload(); } },
  });
  dialog.querySelector("[data-cancel]").remove(); // Close is enough
}

function sendForm(view, o, m) {
  if (!o.mail.connected) return readForm(view, o, m);
  openForm({
    title: `Send to ${names(m)}`, submit: "Send", values: { ...m, emails: m.emails.join(", ") }, note: `It goes from ${o.mail.address || "the company's email account"}.`,
    fields: [{ name: "emails", label: "To", required: true, wide: true }, { name: "subject", label: "Subject", required: true, wide: true }, { name: "body", label: "Message", type: "textarea", required: true, wide: true }],
    onSubmit: async (d) => { await view.post(`/orders/${o.id}/messages/send`, { ...d, ...(m.state === "failed" && d.emails === m.emails.join(", ") ? { emails: undefined } : {}), message_id: m.id }); view.toast("It goes out within a minute"); await view.reload(); },
  }).querySelector("textarea").rows = 12;
  return undefined;
}

// ── Who is told ─────────────────────────────────────────────────────────
const HOW = { department: "By their department", role: "By their role", admin: "Nobody does this yet, so administrators are told" };

export async function teamsTab(view) {
  const { teams, users, mail } = await view.get("/teams");
  const admin = can("po_automation.limits");
  const who = (t) => {
    if (t.outside) return html`${t.id === "supplier" ? "Each supplier's saved email address" : "The customer's saved email address"}<span class="sub">${t.by_itself ? "Goes by itself" : "You press Send each time"}</span>`;
    if (t.id === "worker") return html`Whoever has work on the order<span class="sub">In the Inbox when they can sign in, else by their work email</span>`;
    return html`${t.members.map((m) => m.name).join(", ")}${t.emails.length > 0 && html`<span class="sub">And ${t.emails.join(", ")}</span>`}${HOW[t.how] && html`<span class="sub">${HOW[t.how]}</span>`}`;
  };
  view.show(html`
    ${card("Who is told when an order is approved", table([
      ["Team", (t) => html`<b>${t.label}</b><span class="sub">${t.about}</span>`], ["Who", (t) => (t.is_on ? who(t) : html`<span class="muted">Nobody</span>`)], ["", (t) => badge(t.is_on ? "active" : "draft", t.is_on ? "On" : "Off")],
      ...(admin ? [["", (t) => button("Change", "team", { id: t.id }), "do"]] : []),
    ], teams), { note: "One approval sends each team its own part: what to make, give out, buy, check or pay, and who works when. Every figure comes from the plan." })}
    ${card("Email", mail.connected ? html`<p>Messages go out from ${mail.address || "the account set up on this server"}.</p>` : html`<p>No email account is connected. Staff who can sign in read theirs in the Inbox, and every email is kept ready to send on the order.</p>`,
      { actions: can("dms.admin") && html`<a class="btn sm" href="#/module/inbox/email">${mail.connected ? "Email account" : "Connect an email account"}</a>` })}`);
  view.actions = { team: ({ id }) => teamForm(view, teams.find((t) => t.id === id), users) };
}

function teamForm(view, t, users) {
  const inside = !t.outside && t.id !== "worker";
  const picked = new Set(t.user_ids);
  openForm({
    title: t.label, note: t.about,
    fields: [
      { name: "is_on", label: t.outside ? "Write this message" : "Tell them", type: "checkbox", value: t.is_on, wide: true },
      ...(t.outside ? [{ name: "by_itself", label: "Send it by itself, without anyone pressing Send", type: "checkbox", value: t.by_itself, wide: true, help: t.id === "supplier" ? "It still waits while the purchase order needs approval." : "An email can't be called back once it has gone." }] : []),
      ...(inside ? [{ heading: "Who is told" }, ...users.map((u) => ({ name: u.id, label: `${u.name}${u.department && u.department !== "General" ? `, ${u.department.toLowerCase()}` : ""}`, type: "checkbox", value: picked.has(u.id) })),
        { name: "emails", label: "Other email addresses", value: t.emails.join(", "), placeholder: "stores@yourcompany.in", wide: true, help: "Leave everything empty to go by department and role." }] : []),
    ],
    onSubmit: async (d) => {
      await view.put(`/teams/${t.id}`, { is_on: d.is_on, by_itself: d.by_itself, user_ids: inside ? users.filter((u) => d[u.id]).map((u) => u.id) : [], emails: d.emails || "" });
      view.toast("Saved");
      await view.reload();
    },
  });
}
