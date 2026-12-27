import { badge, button, card, confirmAction, date, facts, html, meter, openForm, qty, table, today } from "/js/ui.js";
import { people, picked, pickPeople, taxYear } from "./shared.js";

const REVIEW = { goals: ["pending", "Goals to agree"], active: ["info", "Working on goals"], submitted: ["pending", "Waiting for the reviewer"], done: ["ok", "Finished"] };
const RATINGS = [["5", "5, far above the goal"], ["4", "4, above the goal"], ["3", "3, met the goal"], ["2", "2, partly met"], ["1", "1, not met"]];
export const reviewBadge = (r) => badge(...REVIEW[r.status]);

export async function growthTab(view) {
  const [{ rounds }, { trainings }, c] = await Promise.all([view.get("/review-rounds"), view.get("/trainings"), view.get("/options")]);
  const staff = people(c);
  const year = taxYear();
  view.show(html`
    ${rounds.map((r) => card(r.name, table([["Name", (x) => button(x.full_name, "review", { id: x.id })], ["Work", (x) => x.designation], ["Reviewed by", (x) => x.reviewer], ["Status", reviewBadge], ["Result", (x) => (x.rating ? `${x.rating} of 5` : ""), "num"]], r.reviews, { export: r.name }),
      { note: `${date(r.from_date)} to ${date(r.to_date)}, ${r.reviews.filter((x) => x.status === "done").length} of ${r.reviews.length} finished${r.status === "closed" ? ", closed" : ""}`, actions: r.status === "open" && button("Close round", "close", { id: r.id }) }))}
    ${card(rounds.length ? "New review round" : "Reviews", html`<p class="muted">Each person agrees a few goals with their manager, rates themselves at the end, and gets the manager's rating. They do this in My HR.</p>`, { actions: button("Start a round", "start", {}, rounds.length ? "" : "primary") })}
    ${card("Training", table([["Training", (t) => html`${t.title}<div class="sub">${t.trainer}</div>`], ["Date", (t) => html`${date(t.held_on)}<div class="sub">${t.place}</div>`], ["People", (t) => (t.status === "done" ? `${t.people.filter((p) => p.status === "attended").length} of ${t.people.length} came` : t.people.length), "num"],
      ["Valid for", (t) => (t.valid_months ? `${t.valid_months} months` : "")], ["Status", (t) => badge(t.status)],
      ["", (t) => t.status === "planned" && html`${button("Edit", "course", { id: t.id })}${t.held_on <= today() && button("Who came", "record", { id: t.id })}${button("Cancel training", "cancel", { id: t.id })}`, "do"]], trainings, "Plan safety, machine and quality training, and see whose certificate runs out."), { actions: button("Plan training", "course") })}`);
  view.actions = {
    review: ({ id }) => view.go(reviewScreen, { id, back: growthTab }),
    close: ({ id }) => confirmAction("Close this round?", "Goals and ratings can no longer be changed.", "Close round", () => view.post(`/review-rounds/${id}/close`).then(view.reload)),
    start: () => openForm({ title: "Start a review round", submit: "Start", note: "Everyone who works here now is included. Their manager reviews them.", fields: [{ name: "name", label: "Name", required: true, value: `Yearly review ${year}-${String(year + 1).slice(2)}` }, { name: "from_date", label: "From", type: "date", required: true, value: `${year}-04-01` }, { name: "to_date", label: "To", type: "date", required: true, value: `${year + 1}-03-31` }], onSubmit: (d) => view.post("/review-rounds", d).then(view.reload) }),
    course: ({ id }) => {
      const old = trainings.find((t) => t.id === id);
      openForm({ title: old ? "Edit training" : "Plan training", values: old, fields: [{ name: "title", label: "Training", required: true, placeholder: "Fire safety" }, { name: "held_on", label: "Date", type: "date", required: true }, { name: "trainer", label: "Trainer" }, { name: "place", label: "Place" }, { name: "hours", label: "Hours", type: "number" },
        { name: "valid_months", label: "Must be repeated after, months", type: "number", help: "Leave empty if it is held once" }, { name: "note", label: "Note", wide: true }, ...pickPeople(staff, old?.people.map((p) => p.employee_id))],
      onSubmit: (d) => { const body = { ...Object.fromEntries(Object.entries(d).filter(([k]) => !k.startsWith("person_"))), employee_ids: picked(d) }; return (id ? view.put(`/trainings/${id}`, body) : view.post("/trainings", body)).then(view.reload); } });
    },
    record: ({ id }) => { const t = trainings.find((x) => x.id === id); openForm({ title: "Who came?", note: t.title, fields: t.people.flatMap((p) => [{ name: `person_${p.employee_id}`, label: p.full_name, type: "checkbox", value: true }, { name: `score_${p.employee_id}`, label: "Score, if there was a test" }]),
      onSubmit: (d) => view.post(`/trainings/${id}/record`, { people: t.people.map((p) => ({ employee_id: p.employee_id, status: d[`person_${p.employee_id}`] ? "attended" : "absent", score: d[`score_${p.employee_id}`] })) }).then(view.reload) }); },
    cancel: ({ id }) => confirmAction("Cancel this training?", "It stays in the list as cancelled.", "Cancel training", () => view.post(`/trainings/${id}/record`, { cancel: true }).then(view.reload)),
  };
}

/** One person's goals and review. own: opened from My HR, by the person or their manager. */
export async function reviewScreen(view, { id, own, back }) {
  const base = own ? "/me/reviews" : "/reviews";
  const r = await view.get(`${base}/${id}`);
  const reviewer = !r.mine;
  const rated = r.goals.some((g) => g.own_rating || g.rating);
  view.show(html`
    ${card(r.full_name, facts([["Round", r.cycle], ["Job title", r.designation], ["Reviewed by", r.reviewer], ["Status", reviewBadge(r)], ["Result", r.rating && html`<b>${r.rating} of 5</b>`]]), { actions: html`${button("← Back", "back")}${r.round_open && html`
      ${(r.status === "goals" || (r.status === "active" && reviewer)) && button(r.goals.length ? "Change goals" : "Set goals", "goals", {}, r.status === "goals" ? "primary" : "")}${r.status === "active" && button("Update progress", "progress")}${r.status === "active" && r.mine && button("Write my review", "submit", {}, "primary")}
      ${reviewer && ["active", "submitted"].includes(r.status) && button("Finish review", "finish", {}, "primary")}${!own && ["submitted", "done"].includes(r.status) && button("Reopen", "reopen")}`}` })}
    ${card("Goals", table([["Goal", (g) => html`${g.measure}<div class="sub">${g.objective}</div>`], ["Weight", (g) => `${qty(g.weight)}%`, "num"], ["Achieved", (g) => `${qty(g.achieved)} of ${qty(g.target)} ${g.unit}`, "num"], ["Progress", (g) => meter(g.progress, 100)],
      ...(rated ? [["Own rating", (g) => g.own_rating, "num"], ["Reviewer", (g) => html`${g.rating}<div class="sub">${g.note}</div>`, "num"]] : [])], r.goals, r.mine ? "Write three to five goals. Your manager agrees them." : "Set three to five goals with weights that add up to 100."),
    { note: r.status === "goals" && r.goals.length ? (r.mine ? "Your manager has to agree these goals." : "Open Change goals and save to agree them.") : "" })}
    ${(r.own_comment || r.comment) && card("Comments", facts([["Own", r.own_comment], ["Reviewer", r.comment]]))}`);
  const send = (action) => (d) => view.post(`${base}/${id}/${action}`, d).then(view.reload);
  const perGoal = (fields) => r.goals.flatMap((g) => [{ heading: g.measure }, ...fields(g).map((f) => ({ ...f, name: `${f.name}_${g.id}` }))]);
  const goals = (d, ...names) => r.goals.map((g) => ({ id: g.id, ...Object.fromEntries(names.map((n) => [n, d[`${n}_${g.id}`]])) }));
  const achieved = (g) => ({ name: "achieved", label: `Achieved, of ${qty(g.target)} ${g.unit}`, type: "number", value: g.achieved });
  const comment = { name: "comment", label: "Comment", type: "textarea", wide: true };
  view.actions = {
    back: () => view.go(back), reopen: () => view.post(`/reviews/${id}/reopen`).then(view.reload),
    goals: () => openForm({ title: "Goals", note: "Give each goal a number to reach. Goals with the same objective belong together. The weights add up to 100.", submit: reviewer ? "Agree goals" : "Send to my manager", values: { goals: r.goals.length ? r.goals : undefined }, fields: [{ name: "goals", label: "Goals", rows: [{ name: "objective", label: "Objective", placeholder: "Grow sales" }, { name: "measure", label: "Measured by", required: true, lead: true, placeholder: "New customers" },
      { name: "target", label: "Target", type: "number", required: true }, { name: "unit", label: "Unit" }, { name: "weight", label: "Weight %", type: "number", required: true }] }], onSubmit: send("goals") }),
    progress: () => openForm({ title: "Update progress", fields: perGoal((g) => [achieved(g)]), onSubmit: (d) => send("progress")({ goals: goals(d, "achieved") }) }),
    submit: () => openForm({ title: "My review", submit: "Send to my manager", note: "Rate yourself on each goal.", fields: [...perGoal((g) => [achieved(g), { name: "own_rating", label: "My rating", type: "select", required: true, options: RATINGS }]), comment], onSubmit: (d) => send("submit")({ goals: goals(d, "achieved", "own_rating"), comment: d.comment }) }),
    finish: () => openForm({ title: "Finish review", submit: "Finish", note: `${r.full_name} sees your ratings and comment once you finish.`, fields: [...perGoal((g) => [{ name: "rating", label: g.own_rating ? `Your rating (own rating ${g.own_rating})` : "Your rating", type: "select", required: true, options: RATINGS }, { name: "note", label: "Note" }]), comment], onSubmit: (d) => send("finish")({ goals: goals(d, "rating", "note"), comment: d.comment }) }),
  };
}
