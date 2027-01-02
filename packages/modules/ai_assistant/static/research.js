import { can } from "/js/api.js";
import { badge, button, card, date, dateTime, empty, html, icon, openForm, table } from "/js/ui.js";
import { settingsTab } from "./settings.js";

const STATE = { running: ["running", "Looking"], done: ["done", "Ready"], failed: ["failed", "Did not work"] };
const EXAMPLE = html`<div class="note"><b>Example, not real.</b> The businesses, prices and pages here are made up to show what research looks like. Nothing was looked up.</div>`;

/** Why research can't start now, or nothing. */
function offNote(s) {
  if (!s.may_use) return html`<div class="note">Your role can't use AI. An administrator can change that.</div>`;
  if (!s.connected) return html`<div class="note">AI isn't connected, so nothing can be looked up yet. ${can("core.admin") ? button("Connect it", "settings") : "Ask an administrator to connect it."} Everything else in the ERP works without it.</div>`;
  return !s.research_on && html`<div class="note">Web research is switched off. ${can("core.admin") ? button("Open settings", "settings") : "Ask an administrator to switch it on."}</div>`;
}

export async function researchTab(view) {
  const s = await view.get("/status");
  const { research } = s.may_use ? await view.get("/research") : { research: [] };
  const off = offNote(s);
  view.show(html`${off}
    ${card("What do you want to find out?", html`<ul class="todo">${s.topics.map((t) => html`<li><span class="what"><b>${t.label}</b><span class="sub">${t.hint}</span></span>${!off && button("Look up", "ask", { topic: t.id })}</li>`)}</ul>`,
      { note: `The AI searches public web pages and lists what it finds, each with a link${s.provider === "google" ? ". Google lets only you see what you look up, and it can't be saved to a record." : " and the date of the page."} Check anything important at its source.` })}
    ${card("Looked up before", table([
      ["Question", (r) => html`${button(r.question, "open", { id: r.id })}<span class="sub">${r.topic_label}</span>`],
      ["State", (r) => html`${badge(...STATE[r.status])}${r.is_example && html` ${badge("low", "Example")}`}`], ["Asked by", (r) => r.by], ["When", (r) => dateTime(r.created_at)],
    ], research, { empty: empty("Nothing has been looked up yet.", "", "search"), search: research.length > 5 && "Find research" }))}`);
  view.actions = { settings: () => view.jump("settings", settingsTab), open: ({ id }) => view.go(resultScreen, { id }), ask: ({ topic }) => ask(view, s, s.topics.find((t) => t.id === topic)) };
}

function ask(view, status, topic, question = "") {
  openForm({
    title: topic.label, note: topic.hint, submit: "Look it up",
    fields: [
      { name: "question", label: "What do you want to know?", type: "textarea", required: true, wide: true, placeholder: topic.example, help: "Only these words are sent to the AI provider and used to search the web. Leave out private details, such as your own prices or a person's name." },
      ...(status.about_business ? [{ name: "with_business", label: "Also send what your business does", type: "checkbox", value: true, wide: true, help: `“${status.about_business}”` }] : []),
    ],
    values: question ? { question } : {},
    onSubmit: async (d) => { const { id } = await view.post("/research", { ...d, topic: topic.id }); await view.go(resultScreen, { id }); },
  });
}

export async function resultScreen(view, { id }) {
  const [r, status] = await Promise.all([view.get(`/research/${id}`), view.get("/status")]);
  const topic = status.topics.find((t) => t.id === r.topic);
  const back = button("Back", "back");
  const again = topic && !offNote(status) && button("Ask again", "again");
  view.actions = { back: () => view.go(researchTab), again: () => ask(view, status, topic, r.question), save: () => save(view, r, topic) };
  if (r.status !== "done") {
    view.show(card(r.question, r.status === "failed" ? html`<div class="error-box" role="alert">${r.error}</div>`
      : html`<div class="loading" aria-label="Looking"></div><p class="muted">Searching the web and reading pages. This usually takes one to three minutes. You can leave this screen and come back.</p>`, { actions: html`${back} ${r.status === "failed" && again}`, note: r.topic_label }));
    if (r.status === "running") setTimeout(() => { if (view.current() && view.root.isConnected) view.reload(); }, 4000);
    return;
  }
  const of = (kind) => r.findings.filter((f) => f.kind === kind);
  const headings = [...new Set(of("finding").map((f) => f.heading))];
  view.show(html`${r.is_example && EXAMPLE}
    ${card(r.question, html`${r.cut_short && html`<div class="note">The answer was cut short. Ask a narrower question to see the rest.</div>`}
      ${headings.map((h) => html`${h && html`<h4>${h}</h4>`}<ul class="plain">${of("finding").filter((f) => f.heading === h).map((f) => finding(f, r.sources))}</ul>`)}
      ${!headings.length && html`<p class="muted">Nothing was found that could be tied to a page.</p>`}`, { actions: html`${back} ${again} ${!r.private && button("Save to a record", "save", {}, "primary")}`, note: `${r.topic_label}. Asked by ${r.by} on ${dateTime(r.created_at)}` })}
    ${r.suggestions?.map((w) => html`<iframe title="Google Search suggestions" sandbox="allow-popups allow-popups-to-escape-sandbox" srcdoc="${w}" style="width:100%;height:64px;border:0"></iframe>`)}
    ${of("gap").length > 0 && card("Could not confirm", html`<ul class="plain">${of("gap").map((f) => html`<li>${f.text}</li>`)}</ul>`)}
    ${of("idea").length > 0 && card("Worth thinking about", html`<ul class="plain">${of("idea").map((f) => html`<li>${f.text}</li>`)}</ul>`, { note: "Suggestions by the AI, not facts it found." })}
    ${r.saved_to.length > 0 && card("Saved to", html`<ul class="plain">${r.saved_to.map((t) => html`<li><a href="${t.link}">${t.label} ${t.number}</a> ${t.name}</li>`)}</ul>`, { note: "It is among the notes of each record." })}`);
}

function finding(f, sources) {
  return html`<li>${f.text} ${f.unsure && badge("low", "Not certain")} ${!f.sources.length && badge("low", "No source, check it yourself")}
    ${f.sources.map((i) => sources[i]).map((s) => html`<span class="sub"><a href="${s.url}" target="_blank" rel="noopener noreferrer nofollow">${s.title}</a>, ${s.site !== s.title && `${s.site}, `}${s.dated ? html`${date(s.dated)}${s.old && html` <span class="late">over a year old</span>`}` : "the page gives no date"}</span>`)}</li>`;
}

async function save(view, r, topic) {
  const { types } = await view.api("/api/v1/dms/record-types");
  if (!types.length) throw new Error("There is no kind of record you can save this to.");
  openForm({
    title: "Save to a record", note: "The findings and their links are added to the notes of the record, where your team can read them.",
    fields: [{ name: "record_type", label: "Kind of record", type: "select", required: true, options: types.map((t) => [t.type, t.label]) }, { name: "q", label: "Search", help: "The latest 25 are listed. Type a name or number to find others" }, { name: "record_id", label: "Record", type: "select", required: true, wide: true, options: [] }],
    values: { record_type: types.some((t) => t.type === topic?.record) ? topic.record : types[0].type },
    onChange: (name, scope) => { if (name !== "record_id") fill(scope); },
    onSubmit: async (d) => { await view.post(`/research/${r.id}/save`, d); view.toast("Saved among its notes"); await view.reload(); },
  });
  const form = [...document.querySelectorAll("dialog form")].pop();
  async function fill(scope) {
    const box = scope.querySelector("[name=record_id]");
    const { records } = await view.api(`/api/v1/dms/records?${new URLSearchParams({ type: scope.querySelector("[name=record_type]").value, q: scope.querySelector("[name=q]").value })}`);
    box.innerHTML = html`<option value="">Choose…</option>${records.map((x) => html`<option value="${x.id}">${x.number}${x.name && ` · ${x.name}`}</option>`)}`;
  }
  await fill(form);
}
