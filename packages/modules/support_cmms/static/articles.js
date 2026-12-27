import { can } from "/js/api.js";
import { button, card, date, empty, html, openForm, table } from "/js/ui.js";
import { itemOptions, two } from "./shared.js";

export async function articlesTab(view, query = "") {
  const { articles } = await view.get(`/articles?q=${encodeURIComponent(query)}`);
  view.show(card("Help articles", html`<form class="ask mb-12" data-ask><input type="search" value="${query}" aria-label="Describe the problem" placeholder="Describe the problem: pump noisy after service"><button class="btn">Search</button></form>
    ${table([["Article", (a) => button(a.title, "open", { id: a.id })], ["About", (a) => a.item_name], ["Helped", (a) => (a.helped ? `${a.helped} times` : ""), "num"], ["Updated", (a) => two(date(a.updated_at), a.updated_by_name)], ["", (a) => (a.status === "published" ? "" : a.status === "draft" ? "Draft" : "Archived")]],
      articles, empty(query ? "Nothing matches. Try other words." : "Nothing written yet. Write down how a problem was solved, and it is suggested on the next ticket like it.", query ? button("Show all", "all") : ""))}`,
  { note: "How your team solves problems, for your staff only.", actions: can("cmms.ticket") && button("Write an article", "create", {}, "primary") }));
  view.root.querySelector("[data-ask]").onsubmit = (e) => { e.preventDefault(); view.go(articlesTab, e.target.querySelector("input").value); };
  view.actions = { open: ({ id }) => view.go(articleScreen, id), all: () => view.go(articlesTab), create: () => articleForm(view) };
}

export async function articleForm(view, values = {}, id = null, ticketId = null) {
  const o = await view.get("/options");
  openForm({
    title: id ? "Change the article" : "Write a help article", values: { status: "published", ...values },
    fields: [{ name: "title", label: "The problem, in a customer's words", required: true, wide: true }, { name: "body", label: "What to do", type: "textarea", required: true, wide: true },
      { name: "item_id", label: "About which item", type: "select", options: itemOptions(o), blank: "Any" }, { name: "keywords", label: "Other words for it", placeholder: "noise, vibration" },
      { name: "status", label: "Show it", type: "select", required: true, options: [["published", "To all staff"], ["draft", "Draft, not suggested yet"], ["archived", "No longer used"]] }],
    onSubmit: async (d) => view.jump("articles", articleScreen, (await (id ? view.put(`/articles/${id}`, d) : view.post("/articles", { ...d, ticket_id: ticketId }))).id),
  });
}

export async function articleScreen(view, id) {
  const a = await view.get(`/articles/${id}`);
  view.show(card(a.title, html`<p style="white-space:pre-line;max-width:70ch">${a.body}</p>
    <div class="actions mt-16">${button("← All articles", "back")}${button("This solved it", "helped")}${can("cmms.ticket") && button("Change", "edit")}</div>`,
  { note: [a.item_name, `updated ${date(a.updated_at)} by ${a.updated_by_name}`, a.helped && `helped ${a.helped} times`].filter(Boolean).join(" · ") }));
  view.actions = {
    back: () => view.go(articlesTab), edit: () => articleForm(view, a, id),
    helped: async () => { await view.post(`/articles/${id}/helped`); view.toast("Thank you. It will be suggested more often."); view.reload(); },
  };
}
