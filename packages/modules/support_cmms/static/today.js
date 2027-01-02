import { can } from "/js/api.js";
import { button, card, date, dateTime, dueNote, empty, figures, html, icon, rupees } from "/js/ui.js";
import { contractScreen } from "./contracts.js";
import { assetScreen } from "./equipment.js";
import { jobScreen } from "./jobs.js";
import { ticketScreen, newTicket } from "./tickets.js";
import { coverText, link, tag } from "./shared.js";

const row = (tone, pic, title, note, action) => html`<li class="is-${tone}"><span class="mark">${icon(pic)}</span><div class="what"><b>${title}</b><div class="muted small">${note}</div></div><div class="actions">${action}</div></li>`;

export async function todayTab(view) {
  const s = await view.get("/summary");
  const manages = can("cmms.write");
  const todo = [
    ...s.stopped.map((x) => row("danger", "alert", `${x.asset_name} has stopped`, html`${x.customer_name || "Your own machine"} · since ${dateTime(x.since)}`, button(x.job_no, "job", { id: x.job_id }))),
    ...s.late_tickets.map((t) => row("danger", "clock", t.subject, html`${t.customer_name} · promised for ${dateTime(t.first_response_at ? t.resolve_due : t.respond_due)}`, button(t.ticket_no, "ticket", { id: t.id }))),
    ...(can("cmms.approve") ? s.to_close : []).slice(0, 5).map((j) => row("warn", "check", `Check and close ${j.job_no}`, html`${j.title}${j.customer_name && ` · ${j.customer_name}`}`, button("Open", "job", { id: j.id }))),
    ...(manages ? s.bills_due : []).slice(0, 5).map((b) => row("info", "wallet", `Bill ${b.customer_name}${b.amount ? ` ${rupees(b.amount)}` : ""}`, html`${b.contract_no} · due ${date(b.due_on)}`, button("Open", "contract", { id: b.contract_id }))),
    ...s.renewals.slice(0, 5).map((c) => row("warn", "clock", `${c.customer_name}: contract ${c.days_left < 0 ? "has ended" : "ends soon"}`, html`${c.contract_no}${c.value ? ` · ${rupees(c.value)}` : ""} · ${date(c.end_on)}, ${dueNote(c.end_on)}`, button("Open", "contract", { id: c.id }))),
  ];
  view.show(html`
    ${figures([
      ["Open tickets", s.open_tickets, s.late_count ? `${s.late_count} late` : "none late", s.late_count > 0],
      ["Open jobs", s.open_jobs, s.unassigned_jobs ? `${s.unassigned_jobs} without a technician` : "all given out", s.unassigned_jobs > 0],
      ["Machines stopped", s.stopped.length],
      manages && ["To check or bill", s.to_close.length + s.bills_due.length, "finished jobs and contracts"],
      ["Contracts running", s.active_contracts, s.renewals.length ? `${s.renewals.length} to renew` : ""],
      ["Solved in time", s.sla.resolve_pct === null ? "–" : `${s.sla.resolve_pct}%`, "last 90 days"]])}
    <div class="grid-main">
      ${card("Needs you now", todo.length ? html`<ul class="todo">${todo}</ul>` : empty(s.has_data ? "Nothing is waiting. Everything is on time." : "Nothing here yet. Log your first ticket, or add the equipment you look after.", "", "check"),
        { actions: can("cmms.ticket") && button("New ticket", "create", {}, "primary") })}
      <div>${card("Is it covered?", html`<form class="ask" data-lookup><input type="search" aria-label="Serial number, customer or phone" placeholder="Serial number, customer or phone" required minlength="2"><button class="btn">Check</button></form><div data-found></div>`,
        { note: "Find a unit and see its warranty or contract." })}
      ${!s.has_data && manages && card("See it with examples", html`<p class="muted mb-12">Adds sample customers, equipment, contracts, tickets and jobs to this company, with stock and accounts entries. There is no undo, so use it on a trial company.</p>${button("Load sample data", "sample")}`)}</div>
    </div>`);
  view.root.querySelector("[data-lookup]").onsubmit = async (e) => {
    e.preventDefault();
    const box = view.root.querySelector("[data-found]");
    try {
      const { assets, found } = await view.get(`/lookup?q=${encodeURIComponent(e.target.querySelector("input").value)}`);
      box.innerHTML = html`<div class="answer">${assets.length ? html`<ul class="todo">${assets.slice(0, 8).map((a) => html`<li><div class="what">${link(a.name, "asset", { id: a.id })} ${tag(a.cover.kind)}
          <div class="muted small">${[a.serial_no || a.asset_no, a.customer_name].filter(Boolean).join(" · ")}</div><div class="mt-8">${coverText(a.cover)}</div></div></li>`)}</ul>` : html`<p>No unit matches. Check the number, or add it under Equipment.</p>`}
        ${found > 8 && html`<p class="muted small">Showing 8 of ${found}. Type more to narrow it down.</p>`}</div>`;
    } catch (err) {
      view.toast(err.message, "error");
    }
  };
  view.actions = {
    ticket: ({ id }) => view.jump("tickets", ticketScreen, id), job: ({ id }) => view.jump("jobs", jobScreen, id),
    contract: ({ id }) => view.jump("contracts", contractScreen, id), asset: ({ id }) => view.jump("equipment", assetScreen, id),
    create: () => newTicket(view),
    sample: async () => {
      await view.post("/sample-data");
      view.toast("Sample data loaded");
      view.reload();
    },
  };
}
