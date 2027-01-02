import { can } from "/js/api.js";
import { badge, button, card, dateTime, empty, html, table } from "/js/ui.js";
import { settingsTab } from "./settings.js";

const STATE = { running: ["running", "Working"], done: ["done", "Answered"], failed: ["failed", "Did not work"] };

const box = (placeholder, label) => html`<form class="ask" data-ask><input name="question" aria-label="Your question" maxlength="1000" autocomplete="off" required placeholder="${placeholder}"><button class="btn btn-primary">${label}</button></form>`;

function listen(view, after) {
  const form = view.root.querySelector("[data-ask]");
  if (form) form.onsubmit = async (e) => { e.preventDefault(); await ask(view, form.question.value, after, form.querySelector("button")); };
}

async function ask(view, question, after, send) {
  if (send) send.disabled = true;
  try {
    const { id } = await view.post("/questions", { question, ...(after && { after }) });
    await view.go(answerScreen, { id });
  } catch (err) {
    view.toast(err.message, "error");
    if (send) send.disabled = false;
  }
}

export async function askTab(view) {
  const r = await view.get("/questions");
  const off = r.why_not && html`<div class="note">${r.why_not} ${can("core.admin") && button("Open settings", "settings")} The other tabs work without AI.</div>`;
  view.show(html`${off}
    ${card("Ask about your company", html`${!r.why_not && box("Which customers pay late, and how much do they owe?", "Ask")}
      ${r.why_not ? html`<p class="muted">Questions it can answer once it is on:</p><ul class="plain">${r.examples.map((q) => html`<li>${q}</li>`)}</ul>` : html`<div class="chips">${r.examples.map((q) => button(q, "ask", { question: q }))}</div>`}`,
      { note: `It looks things up in the records you may see${r.can_see.length ? `: ${r.can_see.join(", ").toLowerCase()}` : ""}. It can't change, order or send anything. Only you see your questions.` })}
    ${card("Asked before", table([["Question", (q) => button(q.question, "open", { id: q.id })], ["State", (q) => badge(...STATE[q.status])], ["When", (q) => dateTime(q.created_at)]], r.questions, { empty: empty("You haven't asked anything yet.", "", "search"), search: r.questions.length > 8 && "Find a question" }))}`);
  view.actions = { settings: () => view.jump("settings", settingsTab), open: ({ id }) => view.go(answerScreen, { id }), ask: ({ question }) => ask(view, question) };
  listen(view);
}

/** The answer as paragraphs and lists. Its words are always shown as text, never as markup or links. */
function words(answer) {
  const blocks = [];
  for (const line of answer.split("\n").map((l) => l.trim())) {
    const item = line.match(/^[-*•]\s+(.*)/);
    const last = blocks.at(-1);
    if (item) last?.items ? last.items.push(item[1]) : blocks.push({ items: [item[1]] });
    else if (line) blocks.push({ text: line });
  }
  return blocks.map((b) => (b.items ? html`<ul class="plain">${b.items.map((i) => html`<li>${i}</li>`)}</ul>` : html`<p>${b.text}</p>`));
}

async function answerScreen(view, { id }) {
  const q = await view.get(`/questions/${id}`);
  const back = button("Back", "back");
  view.actions = { back: () => view.go(askTab), again: () => ask(view, q.question), copy: async () => { await navigator.clipboard.writeText(q.answer); view.toast("Copied"); } };
  if (q.status !== "done") {
    view.show(card(q.question, q.status === "failed" ? html`<div class="error-box" role="alert">${q.error}</div>` : html`<div class="loading" aria-label="Working"></div><p class="muted">Looking through your records. This usually takes less than a minute. You can leave this screen and come back.</p>`, { actions: html`${back} ${q.status === "failed" && button("Ask again", "again")}` }));
    if (q.status === "running") setTimeout(() => { if (view.current() && view.root.isConnected) view.reload(); }, 2500);
    return;
  }
  view.show(html`${card(q.question, html`
      ${q.unknown.length > 0 && html`<div class="note"><b>Check before you use this.</b> These figures were not found in your records or in a sum the ERP worked out: ${q.unknown.join(", ")}.</div>`}
      ${q.cut_short && html`<div class="note">The answer was cut short. Ask a narrower question to see the rest.</div>`}${words(q.answer)}`,
    { actions: html`${back} ${button("Copy", "copy")}`, note: `Written by AI from your records on ${dateTime(q.created_at)}` })}
    ${card("Where this comes from", html`${q.looked.length ? html`<ul class="plain">${q.looked.map((l) => html`<li>${l.label}${l.detail && html`<span class="sub">${l.detail}</span>`}</li>`)}</ul>` : html`<p class="muted">It looked at no records, so treat this as general advice.</p>`}
      ${q.records.length > 0 && html`<h4 class="mt-12">Records it names</h4><div class="chips">${q.records.map((r) => html`<a class="btn sm" href="${r.link}">${r.number}</a>`)}</div>`}`,
      { note: q.looked.length > 0 && q.unknown.length === 0 && "Every figure in the answer was found in these records, or in a sum the ERP worked out from them. Whether it draws the right conclusion is for you to judge." })}
    ${card("Ask more about this", box("And compared with last month?", "Ask"))}`);
  listen(view, id);
}
