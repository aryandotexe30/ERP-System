// What to do today, every lead, and one lead with its plan.
import { STATES, stateName, whatsApp } from "/js/india.js";
import { badge, button, card, changed, date, empty, facts, figures, html, openForm, qty, rupees, sentence, table, today } from "/js/ui.js";
import { again, due, level, page, pct, product, sample, suggestions, worth, write } from "./kit.js";

const DID = [["call", "Called"], ["message", "Sent a message"], ["email", "Sent an email"], ["meeting", "Met them"], ["note", "Just a note"]];
const WENT = [["interested", "Interested"], ["reached", "Spoke, nothing decided"], ["no_answer", "No answer"], ["not_now", "Not now"]];
const went = Object.fromEntries(WENT);
const WHY_LOST = ["Price", "Delivery too late", "Sample or quality", "They stopped answering", "Payment terms", "Order too small", "Bought from someone else", "Not needed now", "Not a real enquiry"];
const number = (v) => (Number(v) ? Number(v) : "");
const name = (l) => html`${button(l.title, "open", { id: l.id })}${sample(l)}<span class="sub">${[l.name !== l.title && l.name, l.city || stateName(l.state_code)].filter(Boolean).join(", ")}</span>`;

const openLead = (view) => {
  const { id } = view.query;
  return id && { id };
};

export async function todoTab(view) {
  const wanted = openLead(view);
  if (wanted) return view.go(leadScreen, wanted);
  const { leads } = await view.get("/list");
  const open = leads.filter((l) => l.outcome === "open");
  const order = (a, b) => b.next.late - a.next.late || a.next.due_on.localeCompare(b.next.due_on) || b.score - a.score;
  const now = open.filter((l) => l.next && l.next.due_on <= today()).sort(order);
  const late = now.filter((l) => l.next.late);
  const coming = open.filter((l) => l.next && l.next.due_on > today()).sort(order).slice(0, 15);
  const rows = (list, none) => table([["Lead", name], ["Next step", (l) => due(l.next)], ["Wants", product], ["Worth", (l) => worth(l.value), "num"], ["Looks", level], ["With", (l) => l.person || "Nobody"]], list, { empty: none, search: list.length > 8 && "Find a lead" });
  view.show(html`
    ${figures([["To do now", now.length, late.length ? `${late.length} past their date` : "None are late", late.length > 0], ["Open leads", open.length, rupees(open.reduce((s, l) => s + l.value, 0))], ["Hot", open.filter((l) => l.level === "hot").length, "65 points or more"], ["Nobody spoke to them yet", open.filter((l) => l.next?.key === "contact" || (l.next?.key === "check" && !l.tries)).length]])}
    ${card("To do now", rows(now, leads.length ? "Nothing is due today." : empty("No leads yet. Add one, bring in a list, or look for some.", write() && button("Find leads", "find", {}, "primary"), "search")), { note: "The next step of each lead, the most overdue first", actions: write() && button("New lead", "create", {}, "primary") })}
    ${coming.length > 0 && card("Coming up", rows(coming, ""))}`);
  view.actions = { open: ({ id }) => view.go(leadScreen, { id }), create: () => create(view), find: () => view.navigate("#/module/leads/find") };
}

export async function leadsTab(view) {
  const wanted = openLead(view);
  if (wanted) return view.go(leadScreen, wanted);
  const { leads } = await view.get("/list");
  const open = leads.filter((l) => l.outcome === "open").sort((a, b) => b.score - a.score);
  const closed = leads.filter((l) => l.outcome !== "open").sort((a, b) => b.closed_on.localeCompare(a.closed_on));
  view.show(html`
    ${card("Open leads", table([["Lead", name], ["Wants", product], ["Came from", (l) => html`${l.source_name}<span class="sub">${date(l.received_on)}</span>`], ...(open.some((l) => l.km) ? [["Away", (l) => l.km && `${l.km} km`, "num"]] : []), ["Worth", (l) => worth(l.value), "num"], ["Looks", level], ["Next step", (l) => due(l.next)], ["With", (l) => l.person || "Nobody"]], open,
      { empty: "No open leads.", search: "Find a lead", export: "Leads" }), { note: "The most promising first. Points add up what you know, they are not a chance of winning", actions: write() && button("New lead", "create", {}, "primary") })}
    ${card("Closed", table([["Lead", name], ["Came from", (l) => l.source_name], ["Worth", (l) => worth(l.value), "num"], ["Ended", (l) => badge(l.outcome === "won" ? "won" : "lost")], ["Why", (l) => l.outcome === "lost" && l.lost_reason], ["On", (l) => date(l.closed_on)]], closed, { empty: "None closed yet.", search: "Find a closed lead", export: "Closed leads" }),
      { actions: html`<a class="btn sm" href="#/module/lead_results">What they teach</a>` })}`);
  view.actions = { open: ({ id }) => view.go(leadScreen, { id }), create: () => create(view) };
}

const fields = (s) => [
  { name: "company_name", label: "Business" }, { name: "name", label: "Contact person" }, { name: "phone", label: "Phone", type: "tel" }, { name: "email", label: "Email", type: "email" },
  { name: "city", label: "Town" }, { name: "state_code", label: "State", type: "select", options: STATES, blank: "Not known" }, { name: "website", label: "Website" },
  { name: "source", label: "Came from", type: "select", required: true, options: s.sources }, { heading: "What they need" },
  { name: "item_id", label: "Your product", type: "select", blank: "Not decided, or a new one", options: s.items }, { name: "product_name", label: "Or what they call it" }, { name: "qty", label: "Quantity", type: "number" }, { name: "needed_by", label: "Needed by", type: "date" },
  { name: "estimated_value", label: "Worth about ₹", type: "number", help: "Left empty: quantity times your price" }, { name: "assigned_to", label: "Who looks after it", type: "select", options: s.people, blank: "You" }, { name: "need", label: "What will they use it for?", type: "textarea", wide: true },
];

/** `save` sends the form elsewhere than to the usual address. */
export async function create(view, known = {}, save = (d) => view.post("/list", d)) {
  const s = await view.get("/setup");
  openForm({
    title: "New lead", submit: "Save lead", fields: [...fields(s), { name: "received_on", label: "They asked on", type: "date", value: today() }, { name: "anyway", label: "Add it anyway, even if it looks like one you have", type: "checkbox", wide: true }], values: { source: "manual", ...known },
    onSubmit: async (d) => {
      if (!d.company_name && !d.name) throw new Error("Type the business or the contact person.");
      view.go(leadScreen, { id: (await save(d)).id });
    },
  });
}

// ── One lead ────────────────────────────────────────────────────────────
const MARK = { done: ["done", "Done"], next: ["pending", "Next"], later: ["info", "Later"], skipped: ["draft", "Left out"] };

export async function leadScreen(view, { id, tab }) {
  const l = await view.get(`/one/${id}`);
  const at = (rest = "") => `/one/${id}${rest}`;
  const open = l.outcome === "open";
  const may = write() && open;
  const own = may && !l.deal_id;
  const next = l.plan.find((s) => s.state === "next");
  const talk = l.messages && open && !l.no_contact;
  const jobs = [l.research, l.advice].filter((j) => j?.status === "running");
  view.show(html`
    <section class="card"><div class="card-head"><div><h3>${l.title}${sample(l)}</h3><p>${open ? level(l) : badge(l.outcome === "won" ? "won" : "lost")}</p></div>
      <div class="actions">${button("Back", "back")}${own && button("Change", "edit")}${own && l.website && !l.no_contact && !(l.phone && l.email) && button("Get contact from their website", "site")}${own && button("Close it", "close")}${may && button("Write down a contact", "contact", {}, l.deal_id || next?.key === "deal" ? "" : "primary")}${own && button("Make it a deal", "deal", {}, next?.key === "deal" ? "primary" : "")}
        ${l.deal_id && html`<a class="btn sm ${open && "btn-primary"}" href="#/sales/enquiries?deal=${l.deal_id}">Open the deal</a>`}${write() && l.outcome === "lost" && !l.deal_id && !l.no_contact && button("Open it again", "reopen")}</div></div>
      ${l.no_contact && html`<div class="note">They asked you not to contact them.</div>`}
      ${facts([["Contact", l.name !== l.title && l.name], ["Phone", l.phone && !l.no_contact && html`<a href="tel:${l.phone}">${l.phone}</a>`], ["Email", l.email && !l.no_contact && html`<a href="mailto:${l.email}">${l.email}</a>`], ["Where", [l.city, stateName(l.state_code)].filter(Boolean).join(", ")], ["Distance", l.km && `${l.km} km from ${l.km_from}`], ["Website", l.website && html`<a href="${l.website}" target="_blank" rel="noopener noreferrer nofollow">${l.website}</a>`],
        ["Came from", `${l.source_name}, ${date(l.received_on)}`], ["Already a customer", l.customer], ["Wants", l.item_name || l.product_name], ["For", l.need], ["Quantity", Number(l.qty) > 0 && qty(l.qty)], ["Needed by", date(l.needed_by)], ["Worth", Number(l.value) > 0 && rupees(l.value)], ["With", l.person], ["Why it was lost", l.lost_reason]])}
      ${l.reason && html`<p><b>Why it is a lead.</b> ${l.reason} ${l.by_ai && badge("low", "AI's guess")}</p>`}
      ${l.km && html`<p class="muted small">Found on ${date(l.found_on)} on <a href="${l.source_url}" target="_blank" rel="noopener noreferrer">OpenStreetMap</a>, © its contributors. Volunteers keep this map, so check that the business is still there.</p>`}
      ${l.source_url && !l.km && html`<p class="muted small">Found by AI on ${date(l.found_on)}: ${page(l)}. Open the page and check it before you call.</p>`}
      ${!l.source_url && l.found_on && html`<p class="muted small">Found with AI's web search on ${date(l.found_on)}, on ${l.source_title}. Look at their own website before you call.</p>`}</section>
    <div class="grid-main"><div>
      ${open && card("The plan", html`<ul class="todo">${l.plan.map((s) => html`<li><span class="what"><b>${s.title}</b> ${badge(...MARK[s.state])}<span class="sub ${s.late && "late"}">${s.state === "done" ? date(s.done_on) : s.due_on ? `${s.state === "next" ? "By" : "Around"} ${date(s.due_on)}` : ""}</span>
          ${s.state !== "done" && s.state !== "skipped" && s.how.slice(0, s.state === "next" ? 9 : 1).map((h) => html`<span class="sub">${h}</span>`)}</span>
          ${may && s.state === "next" && html`<span class="actions">${!["deal", "quote", "order"].includes(s.key) && button("Done", "done", { step: s.key })}${button("Other date", "move", { step: s.key, due_on: s.due_on })}${!["deal", "order"].includes(s.key) && button("Leave out", "skip", { step: s.key })}</span>`}
          ${may && s.state === "skipped" && button("Put back", "unskip", { step: s.key })}</li>`)}</ul>`,
        { note: "It follows your records. A step ticks itself off when the call, sample, quote or order is written down" })}
      ${card("Calls and messages", table([["When", (c) => date(c.happened_on)], ["What", (c) => html`${Object.fromEntries(DID)[c.kind]}${c.outcome && html`<span class="sub">${went[c.outcome]}</span>`}`], ["Note", (c) => html`${c.note}${c.ask_again_on && html`<span class="sub">Ask again on ${date(c.ask_again_on)}</span>`}`], ["By", (c) => c.by]], l.contacts, "Nothing written down yet."))}
    </div><div>
      ${talk && messageCard(l)}
      ${open && card(`Why ${l.score} points`, html`${table([["", (p) => html`${p.label}<span class="sub">${p.why}</span>`], ["Points", (p) => `${p.points} of ${p.of}`, "num"]], l.score_parts, "")}
        <p class="muted small">${l.same_source.enough ? `You won ${pct(l.same_source.rate)} of ${l.same_source.closed} closed leads that came this way.` : `Too few closed leads came this way to say how often you win them (${l.same_source.closed} so far).`}</p>`)}
      ${own && l.item_id && Number(l.qty) > 0 && card("Can we make it in time?", html`<div data-promise><p class="muted small">Worked out from your stock, machines and the orders you already promised.</p></div>`, { actions: button("Find the date", "promise") })}
    </div></div>
    ${open && adviceCard(l)}${researchCard(l, own)}`);
  again(view, jobs.length);

  const done = (p) => p.then(() => view.reload());
  const contact = (values = {}) => openForm({
    title: "Write down a contact", values: { kind: "call", happened_on: today(), ...values },
    fields: [{ name: "kind", label: "What did you do?", type: "select", required: true, options: DID }, { name: "outcome", label: "How did it go?", type: "select", options: WENT, blank: "Choose…", help: "Not needed for a note" }, { name: "happened_on", label: "When", type: "date", required: true }, { name: "ask_again_on", label: "Ask again on", type: "date", help: "A date you agreed on. It becomes the next date of the plan" }, { name: "note", label: "What they said", type: "textarea", wide: true }],
    onSubmit: (d) => {
      if (d.kind !== "note" && !d.outcome) throw new Error("Say how it went.");
      return done(view.post(at("/contacts"), d));
    },
  });
  view.actions = {
    back: () => view.go(tab === "find" ? todoTab : leadsTab),
    contact: () => contact(),
    edit: async () => {
      const s = await view.get("/setup");
      const f = fields(s), values = { ...l, qty: number(l.qty), estimated_value: number(l.value) };
      openForm({ title: l.title, fields: f, values, onSubmit: (d) => done(view.post(at(), changed(f, values, d))) });
    },
    close: () => openForm({
      title: "Close this lead", submit: "Close it", note: "It counts as lost. The reason shows you later what costs you orders.",
      fields: [{ name: "why", label: "Why?", type: "select", required: true, options: [...WHY_LOST.map((w) => [w, w]), ["", "Something else"]].filter(([v]) => v) }, { name: "more", label: "Anything to add" }, { name: "no_contact", label: "They asked us not to contact them again", type: "checkbox", wide: true }],
      onSubmit: (d) => done(view.post(at("/close"), { reason: d.more ? `${d.why}: ${d.more}` : d.why, no_contact: d.no_contact })),
    }),
    reopen: () => done(view.post(at("/reopen"))),
    deal: async () => { const { deal_id: deal } = await view.post(at("/deal")); view.toast("It is a deal now"); view.navigate(`#/sales/enquiries?deal=${deal}`); },
    done: ({ step }) => (step === "contact" || step === "follow" ? contact() : done(view.post(at(`/steps/${step}`), { done: true }))),
    skip: ({ step }) => done(view.post(at(`/steps/${step}`), { skipped: true })),
    unskip: ({ step }) => done(view.post(at(`/steps/${step}`), { skipped: false })),
    move: ({ step, due_on }) => openForm({ title: "Another date", fields: [{ name: "due_on", label: "Do it by", type: "date", required: true, value: due_on }], onSubmit: (d) => done(view.post(at(`/steps/${step}`), d)) }),
    promise: async () => {
      const p = await view.get(at("/promise"));
      view.root.querySelector("[data-promise]").innerHTML = p.ok ? html`<p>It can go on <b>${date(p.ready)}</b>${p.in_time !== null && html` ${p.in_time ? badge("ok", "In time") : badge("critical", `Wanted by ${date(l.needed_by)}`)}`}</p><p class="muted small">After everything you already promised. Nothing is set aside.</p>` : html`<p class="muted">${p.why}</p>`;
    },
    copy: async ({ which }) => { await navigator.clipboard.writeText(words(l)[which]); view.toast("Copied"); },
    site: async () => {
      view.toast("Reading their website");
      const got = await view.post(at("/site"));
      openForm({
        title: "From their website", submit: "Save", note: `Found on ${got.page}. Check it before you save.`, values: { phone: l.phone || got.phone, email: l.email || got.email },
        fields: [{ name: "phone", label: "Phone", type: "tel" }, { name: "email", label: "Email", type: "email" }], onSubmit: (d) => done(view.post(at(), d)),
      });
    },
    research: () => done(view.post(at("/research"))),
    advise: () => done(view.post(at("/advice"))),
  };
}

const words = (l) => ({ en: l.messages?.en, hi: l.messages?.hi, ai_en: l.advice?.result.message_en, ai_hi: l.advice?.result.message_hi });

function send(l, which) {
  const text = words(l)[which];
  const chat = whatsApp(l.phone, text);
  return html`<div class="actions">${button("Copy", "copy", { which })}${chat && html`<a class="btn sm" href="${chat}" target="_blank" rel="noopener">WhatsApp</a>`}${l.email && html`<a class="btn sm" href="mailto:${l.email}?body=${encodeURIComponent(text)}">Email</a>`}</div>`;
}

const messageCard = (l) => card("A message to start from", html`<p>${l.messages.en}</p>${send(l, "en")}<p lang="hi">${l.messages.hi}</p>${send(l, "hi")}`, { note: "Nothing is sent by itself. Read it, change it, send it, then write it down as a contact" });

function adviceCard(l) {
  const a = l.advice;
  const start = write() && !l.ai.advice && !l.no_contact && a?.status !== "running" && button(a ? "Ask again" : "Ask AI", "advise");
  const title = "Prepare for the call";
  const ask = ["What do you use today, and for what exactly?", "How much do you need in a month, and in which size?", "What would you change about your present supplier?", "Who decides, and by when?", "How many days do you need to pay?"];
  const standard = html`<h4>Ask them</h4><ul class="plain">${ask.map((q) => html`<li>${q}</li>`)}</ul>`;
  if (!a || a.status !== "done") {
    return card(title, html`${a?.status === "running" && html`<div class="loading" aria-label="Writing"></div><p class="muted">AI is preparing advice for this lead. It takes about a minute.</p>`}${a?.status === "failed" && html`<div class="error-box" role="alert">${a.error}</div>`}${standard}
      ${l.ai.advice ? html`<p class="muted small">AI can add likely objections and a message made for this lead. ${l.ai.advice}</p>` : html`<p class="muted small">AI can add likely objections and a message made for this lead. It gets this lead without phone, email or contact person, what was found about it, and the names of your products. No prices or customers.</p>`}`, { actions: start });
  }
  const r = a.result;
  return card(title, html`
    ${r.unknown.length > 0 && html`<div class="note">AI wrote figures that are not in your records: ${r.unknown.join(", ")}. Don't use them.</div>`}
    <div class="grid-2"><div><h4>Why they may buy</h4><ul class="plain">${r.why.map((w) => html`<li>${w}</li>`)}</ul><h4>What to offer first</h4><p>${r.offer}</p><h4>Ask them</h4><ul class="plain">${r.questions.map((q) => html`<li>${q}</li>`)}</ul></div>
    <div><h4>What they may say</h4><ul class="plain">${r.objections.map((o) => html`<li><b>${o.they_say}</b><span class="sub">${o.you_say}</span></li>`)}</ul><h4>A message</h4><p>${r.message_en}</p>${send(l, "ai_en")}<p lang="hi">${r.message_hi}</p>${send(l, "ai_hi")}</div></div>`,
  { actions: start, note: `Written by AI on ${date(a.created_at)}${r.with_research ? ", using what it found on the web" : ", without web research"}. These are guesses to start from, not facts` });
}

function researchCard(l, own) {
  const r = l.research;
  if (!r && !own) return "";
  const start = own && !l.ai.web && r?.status !== "running" && button(r ? "Look again" : "Look them up", "research");
  const title = "What is public about them";
  if (!r || r.status !== "done") {
    return card(title, html`${r?.status === "running" && html`<div class="loading" aria-label="Looking"></div><p class="muted">Searching the web. This usually takes one to three minutes. You can leave this screen and come back.</p>`}${r?.status === "failed" && html`<div class="error-box" role="alert">${r.error}</div>`}
      ${!r && html`<p class="muted small">${l.ai.web || "AI searches public pages for what they make, their size and recent news, each with its page and date. Only the business name, town and website are sent."}</p>`}`, { actions: start });
  }
  const of = (kind) => r.result.findings.filter((f) => f.kind === kind);
  const list = (rows) => html`<ul class="plain">${rows.map((f) => html`<li>${f.text} ${f.unsure && badge("low", "Not certain")} ${f.kind === "finding" && !f.sources.length && badge("low", "No source, check it yourself")}
    ${f.sources.map((i) => r.result.sources[i]).map((s) => html`<span class="sub"><a href="${s.url}" target="_blank" rel="noopener noreferrer nofollow">${s.title}</a>, ${s.site}, ${s.dated ? html`${date(s.dated)}${s.old && html` <span class="late">over a year old</span>`}` : "the page gives no date"}</span>`)}</li>`)}</ul>`;
  return card(title, html`${list(of("finding"))}${of("gap").length > 0 && html`<h4>Could not confirm</h4>${list(of("gap"))}`}${of("idea").length > 0 && html`<h4>${sentence("AI's opinion")}</h4>${list(of("idea"))}`}${suggestions(r.result)}`, { actions: start, note: `Looked up by AI on ${date(r.created_at)}: ${r.question}. Check anything important at its page${r.result.private ? ". Found by Google, so only you see it" : ""}` });
}
