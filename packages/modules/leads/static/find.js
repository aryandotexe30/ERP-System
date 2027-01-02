// New leads from your own records, from the web, and from a file.
import { badge, button, card, confirmAction, date, html, openForm, rupees, table } from "/js/ui.js";
import { again, page, plural, sites, suggestions, write } from "./kit.js";
import { create, leadScreen } from "./leads.js";
import { nearbyActions, nearbyCard } from "./nearby.js";

const KIND = { stopped: "Stopped ordering", also: "Could buy more", quote: "Quote without an answer", lost: "Lost, worth asking again" };
const LISTS = [["portal", "An enquiry portal"], ["campaign", "An advert or fair"], ["web", "Your website"], ["referral", "Referrals"], ["email", "Emails"], ["found", "A list we made ourselves"]];

const NAMED = /^(.{2,150}?) ?\(([^()]{2,100})\): /;
const map = (words, where) => `https://www.google.com/maps/search/${encodeURIComponent(`${words} in ${where}`)}`;

const encode = (file) => new Promise((done, fail) => {
  const reader = new FileReader();
  reader.onload = () => done(reader.result.split(",")[1] || "");
  reader.onerror = () => fail(new Error("The file could not be opened."));
  reader.readAsDataURL(file);
});

export async function findTab(view) {
  const [{ records }, web, s, near] = await Promise.all([view.get("/records"), view.get("/found"), view.get("/setup"), view.get("/nearby")]);
  const { search, ideas } = web;
  const own = search?.status === "done" && search.result.private && search.result;
  const lines = (kind) => own.findings.map((f, line) => ({ f, line })).filter(({ f }) => f.kind === kind);
  const open = (id) => view.go(leadScreen, { id, tab: "find" });
  view.show(html`
    ${nearbyCard(near)}
    ${card("From the web", html`
      ${s.ai.web && html`<div class="note">${s.ai.web} Everything else here works without it.</div>`}
      ${search?.status === "running" && html`<div class="loading" aria-label="Looking"></div><p class="muted">Searching: ${search.question} This usually takes one to three minutes. You can leave this screen and come back.</p>`}
      ${search?.status === "failed" && html`<div class="error-box" role="alert">${search.error}</div>`}
      ${own && html`<p class="muted small">Searched on ${date(search.created_at)}: ${search.question} “Probable need” is AI's guess. Open the page and check the town before you add one. Only you see this list, and your next search replaces it.</p>
        <ul class="todo">${lines("finding").map(({ f, line }) => html`<li><span class="what">${f.text}${sites(f, own)}</span>${write() && f.sources.length > 0 && NAMED.test(f.text) && button("Add as a lead", "pick", { line })}</li>`)}</ul>
        ${[["gap", "Could not confirm"], ["idea", "AI's opinion"]].map(([kind, title]) => lines(kind).length > 0 && html`<h4>${title}</h4><ul class="plain">${lines(kind).map(({ f }) => html`<li>${f.text}${sites(f, own)}</li>`)}</ul>`)}${suggestions(own)}`}
      ${search?.status === "done" && !own && html`<p class="muted small">Last search, ${date(search.created_at)}: ${search.question} ${plural(search.result.found, "new business", "new businesses")}${search.result.known > 0 && `, ${search.result.known} you already have or decided on`}${search.result.left_out > 0 && `, ${search.result.left_out} left out because no page or no clear business stood behind them`}.</p>`}
      ${(!own || web.found.length > 0) && table([["Business", (r) => html`<b>${r.name}</b><span class="sub">${r.city}</span>${r.unsure && badge("low", "Not certain")}`], ["What they do", (r) => html`${r.what}<span class="sub">${page(r)}</span>`], ["Why they may buy", (r) => html`${r.reason} ${badge("low", "AI's guess")}`], ["", (r) => write() && html`${button("Add as a lead", "add", { id: r.id })} ${button("No", "no", { id: r.id })}`, "do"]], web.found, "No businesses are waiting for your decision.")}`,
    { note: "AI searches public pages for businesses that may need what you sell. Each has its page. Nothing becomes a lead until you say so", actions: write() && !s.ai.web && search?.status !== "running" && button("Search the web", "search") })}
    ${card("From your own records", table([["Who", (r) => html`<b>${r.name}</b><span class="sub">${KIND[r.kind]}</span>`], ["What points to it", (r) => r.why], ["Worth about", (r) => rupees(r.worth), "num"], ["", (r) => write() && html`${button("Add as a lead", "take", { origin: r.origin })} ${button("Not now", "drop", { origin: r.origin })}`, "do"]],
      records, { empty: "Nothing to win back right now. Customers who stop ordering, quotes without an answer and old lost deals show up here.", search: records.length > 8 && "Find", export: records.length > 0 && "Leads from your records" }), { note: "People who already know you. These are usually the easiest to win" })}
    ${card("Who could buy this?", html`${ideas?.status === "running" && html`<div class="loading" aria-label="Thinking"></div><p class="muted">AI is thinking of who needs your products. It takes about a minute.</p>`}${ideas?.status === "failed" && html`<div class="error-box" role="alert">${ideas.error}</div>`}
      ${ideas?.status === "done" ? table([["Kind of business", (k) => html`<b>${k.kind}</b><span class="sub">${k.why}</span>`], ["Would buy", (k) => k.product], ["", (k) => html`<a class="btn sm" href="${map(k.search, ideas.result.where)}" target="_blank" rel="noopener noreferrer">See on the map</a> ${write() && near.on && k.nearby?.length > 0 && button("Find nearby", "nearby", { kinds: k.nearby.join(","), item_id: k.item_id, where: ideas.result.where })} ${write() && !s.ai.web && button("Search the web", "search", { what: k.product, who_buys: k.kind, where: ideas.result.where })} ${write() && button("Add one", "addKind", { item_id: k.item_id, need: k.why })}`, "do"]], ideas.result.kinds, "Nothing came back. Try another place.") : !ideas && html`<p class="muted">${s.ai.advice || "AI reads the names of your products and suggests kinds of businesses that need them. You open the map, pick real ones and add them."}</p>`}`,
    { note: ideas?.status === "done" ? `Ideas by AI for ${ideas.result.where}, ${date(ideas.created_at)}. They are kinds of businesses, not leads: look on the map and check before you add one` : "", actions: write() && !s.ai.advice && ideas?.status !== "running" && button(ideas ? "Think again" : "Ask AI", "ideas") })}
    ${write() && card("From a file", html`<p class="muted">A list from a fair, or the enquiries you download from a portal, as an Excel or CSV file. The first row needs headings. Rows you already have are left out, and nothing is saved before you have seen the check.</p>`, { actions: html`${button("Sample file", "sample")}${button("Choose file", "file")}` })}
    ${write() && card("One at a time", html`<p class="muted">Someone called, wrote or walked in. ${s.ai.advice ? "" : "Paste their email or chat, or the text of their website, and AI fills in the form for you to check."}</p>`, { actions: html`${!s.ai.advice && button("Paste an enquiry", "paste")}${button("New lead", "create")}` })}`);
  again(view, [search, ideas, near.search].some((j) => j?.status === "running"));
  view.actions = {
    ...nearbyActions(view, near, s),
    create: () => create(view),
    addKind: (known) => create(view, { source: "found", ...known }),
    ideas: () => openForm({ title: "Who could buy this?", submit: "Ask AI", note: "AI gets the names of the products you sell and the place you type. No prices or customers.", fields: [{ name: "where", label: "Where do you want customers?", required: true, wide: true, placeholder: "For example: Pune" }], values: { where: ideas?.result.where }, onSubmit: (d) => view.post("/ideas", d).then(view.reload) }),
    paste: () => openForm({
      title: "Paste an enquiry", submit: "Read it", note: "Phone numbers and email addresses are picked out here and are not sent to the AI. The rest of the text is sent, with any names in it. You check the form before anything is saved.",
      fields: [{ name: "text", label: "Their email, chat or the text of their website", type: "textarea", required: true, wide: true }],
      onSubmit: async (d) => {
        const { id } = await view.post("/read", d);
        for (;;) {
          await new Promise((done) => setTimeout(done, 1500));
          const job = await view.get(`/jobs/${id}`);
          if (job.status === "failed") throw new Error(job.error);
          if (job.status === "done") { setTimeout(() => create(view, Object.fromEntries(Object.entries(job.result).filter(([, v]) => v)))); return; }
        }
      },
    }),
    take: async ({ origin }) => open((await view.post("/records", { origin, add: true })).id),
    drop: ({ origin }) => view.post("/records", { origin }).then(view.reload),
    no: ({ id }) => view.post(`/found/${id}`).then(view.reload),
    add: async ({ id }) => {
      try { return await open((await view.post(`/found/${id}`, { add: true })).id); } catch (err) {
        if (!err.message.includes("same name")) throw err;
        return confirmAction("Add it anyway?", err.message.split(". ")[0], "Add it", async () => open((await view.post(`/found/${id}`, { add: true, anyway: true })).id));
      }
    },
    pick: ({ line }) => {
      const [, company, city] = NAMED.exec(own.findings[line].text);
      return create(view, { company_name: company.replace(/\*/g, ""), city, product_name: own.what, source: "found" }, (d) => view.post("/picked", { ...d, job_id: search.id, line }));
    },
    search: (known) => openForm({
      title: "Search the web for customers", submit: "Search", note: "Only these words go to the AI provider and the web search. Leave out prices and names of people.",
      fields: [{ name: "what", label: "What do you sell?", required: true, wide: true, placeholder: "For example: packing tape for cartons" }, { name: "where", label: "Where?", required: true, placeholder: "For example: Pune and Nashik" }, { name: "who_buys", label: "What kind of business buys it?", placeholder: "For example: exporters, courier companies", required: true, help: "Without this, the search finds others who sell the same. Not sure? Ask AI under “Who could buy this?” first" }], values: known,
      onSubmit: (d) => view.post("/found", d).then(view.reload),
    }),
    sample: async () => {
      const { columns } = await view.get("/file");
      const cell = (v) => `"${v.replace(/"/g, '""')}"`;
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([`\ufeff${[columns.map((c) => cell(c.heading)), columns.map((c) => cell(c.example))].map((r) => r.join(",")).join("\r\n")}`], { type: "text/csv" }));
      link.download = "Leads.csv";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    },
    file: () => openForm({
      title: "Bring in a list", submit: "Check the file", note: "Nothing is saved yet.",
      fields: [{ name: "file", label: "Excel (.xlsx) or CSV file", type: "file", accept: ".xlsx,.csv,.txt,.xls", wide: true }, { name: "source", label: "Where is the list from?", type: "select", required: true, value: "portal", options: LISTS }, { name: "assigned_to", label: "Who looks after them", type: "select", options: s.people, blank: "You" }],
      onSubmit: async ({ file, source, assigned_to }) => {
        if (!file) throw new Error("Choose a file first.");
        const body = { name: file.name, content: await encode(file), source, assigned_to };
        view.go(checkedScreen, { body, checked: await view.post("/file/check", body) });
      },
    }),
  };
}

async function checkedScreen(view, { body, checked: c }) {
  const out = [...c.problems.map((p) => ({ ...p, state: ["critical", "Can't be read"] })), ...c.double.map((p) => ({ ...p, state: ["low", "You have it"] }))];
  view.show(card(body.name, html`<p>${badge(c.ready_count ? "ok" : "critical", `${plural(c.ready_count, "lead")} ready`)}${out.length > 0 && ` ${plural(out.length, "row")} will be left out.`}</p>
    <p class="muted small">Columns used: ${c.columns.join(", ")}.${c.ignored.length > 0 && ` Left out: ${c.ignored.join(", ")}.`}</p>
    ${c.ready.length > 0 && html`<h4>The first ones</h4>${table([["Business", (r) => r.company_name || r.name], ["Contact", (r) => html`${r.company_name && r.name}<span class="sub">${[r.phone, r.email].filter(Boolean).join(", ")}</span>`], ["Town", (r) => r.city], ["Wants", (r) => r.product_name || (r.item_id ? "One of your products" : r.need)]], c.ready, "")}`}
    ${out.length > 0 && html`<h4>Left out</h4>${table([["Row", (p) => p.row, "num"], ["Name", (p) => p.what || "–"], ["Why", (p) => html`${badge(...p.state)}<span class="sub">${p.problem}</span>`]], out, { export: "Rows left out" })}`}`,
  { actions: html`${button("Back", "back")}${c.ready_count > 0 && button(`Bring in ${plural(c.ready_count, "lead")}`, "save", {}, "primary")}` }));
  view.actions = {
    back: () => view.go(findTab),
    save: async () => { const { saved } = await view.post("/file", body); view.toast(`${plural(saved, "lead")} brought in`); view.navigate("#/module/leads/leads"); },
  };
}
