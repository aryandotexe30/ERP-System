import { can } from "/js/api.js";
import { button, card, empty, html, openForm, table } from "/js/ui.js";
import { hours, shortDay } from "./shared.js";

export async function peopleTab(view) {
  const p = await view.get("/people");
  const change = can("manufacturing.write");
  if (!p.staff.length) {
    view.show(card("People", empty(p.hr ? "No staff yet. Add them under HR & Payroll, and every plan will say who is free and who does the work." : "HR & Payroll is not part of this installation, so plans count only machines.", p.hr && can("hrms.write") && html`<a class="btn btn-primary" href="#/module/hrms">Open HR &amp; Payroll</a>`)));
    return;
  }
  view.show(html`
    ${p.board.length > 0 && card("Who is free", table([
      ["Person", (r) => html`${r.name}<span class="sub">${r.job}</span>${r.now && html`<span class="sub">Now: ${r.now}</span>`}`], ["Can run", (r) => r.runs.join(", ")],
      ...p.days.map((d, n) => [shortDay(d), (r) => cell(r.days[n])]),
    ], p.board), { note: "Hours left after leave, days off and work already given out. Work that has no name on it yet is shared out evenly." })}
    ${card("Who can run what", table([
      ["Work centre", (c) => html`${c.name}<span class="sub">${c.machines} ${c.machines === 1 ? "machine" : "machines"}, ${c.people} ${c.people === 1 ? "person" : "people"} at each</span>`],
      ["People who can run it", (c) => (c.listed.length ? c.listed.map((x) => x.name).join(", ") : html`<span class="late">Nobody listed</span><span class="sub">Plans count only the machine's time here</span>`)],
      ["Worked on it before", (c) => c.worked_before.slice(0, 4).map((x) => `${x.name} (${x.hours} h)`).join(", ")],
      ...(change ? [["", (c) => button("Choose people", "crew", { id: c.id }), "do"]] : []),
    ], p.centres, { empty: "Add work centres under Manufacturing first." }), { note: "A plan only runs a machine while someone listed for it is free. Shifts and leave come from HR & Payroll." })}`);
  view.actions = { crew: ({ id }) => crewForm(view, p, p.centres.find((c) => c.id === id)) };
}

function cell(d) {
  if (!d.at_work) return html`<span class="muted">${d.word ? d.word.charAt(0).toUpperCase() + d.word.slice(1) : "Off"}</span>`;
  const tip = `${hours(d.at_work)} at work${d.named ? `, ${hours(d.named)} on ${d.on.join(", ")}` : ""}${d.other ? `, ${hours(d.other)} of other work` : ""}`;
  return html`<span data-tip="${tip}">${d.free >= 15 ? html`${hours(d.free)} free` : html`<span class="late">Full</span>`}${d.named > 0 && html`<span class="sub">${d.on.join(", ")}</span>`}</span>`;
}

function crewForm(view, p, centre) {
  const before = new Set(centre.worked_before.map((x) => x.id));
  const listed = new Set(centre.listed.map((x) => x.id));
  const staff = [...p.staff].sort((a, b) => listed.has(b.id) - listed.has(a.id) || before.has(b.id) - before.has(a.id) || a.name.localeCompare(b.name));
  openForm({
    title: `Who can run ${centre.name}?`, note: "Tick everyone you would put on it.",
    fields: [{ name: "people", label: "People needed at one machine", type: "number", required: true, value: centre.people },
      ...staff.map((e) => ({ name: e.id, label: `${e.name}${e.job ? `, ${e.job.toLowerCase()}` : ""}${before.has(e.id) ? " (has worked on it)" : ""}`, type: "checkbox", value: listed.has(e.id), wide: true }))],
    onSubmit: async ({ people, ...ticks }) => { await view.put(`/people/${centre.id}`, { people, employee_ids: staff.filter((e) => ticks[e.id]).map((e) => e.id) }); view.toast("Saved"); await view.reload(); },
  });
}
