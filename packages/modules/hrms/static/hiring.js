import { badge, button, card, confirmAction, date, dateTime, facts, html, money, openForm, openSheet, table, today } from "/js/ui.js";
import { can } from "/js/api.js";
import { EMPLOYMENT, FILE_TYPES, chosenFile, nameOf, openStored, options, people } from "./shared.js";
import { employeeScreen } from "./people.js";

const STAGES = [["applied", "Applied"], ["shortlisted", "Shortlisted"], ["interview", "Interview"], ["offer", "Offer"], ["hired", "Hired"]];
const SOURCES = [["referral", "Someone we know"], ["job_site", "Job site"], ["newspaper", "Newspaper"], ["agency", "Agency"], ["walk_in", "Walked in"], ["campus", "College or ITI"], ["other", "Other"]];
const ANSWERS = [["yes", "Yes"], ["maybe", "Maybe"], ["no", "No"]];
const JOB = { requested: ["pending", "Waiting for approval"], open: ["info", "Open"], filled: ["ok", "Filled"], closed: ["draft", "Closed"], rejected: ["rejected", "Rejected"] };
const years = (n) => (n ? `${n} ${n === 1 ? "year" : "years"}` : "");
const OFFER = { sent: ["pending", "Waiting for an answer"], accepted: ["ok", "Accepted"], declined: ["rejected", "Declined"], withdrawn: ["draft", "Withdrawn"] };

export const feedbackForm = (onSubmit) => openForm({ title: "How did it go?", submit: "Save", fields: [{ name: "rating", label: "Rating", type: "select", required: true, options: [["5", "5, excellent"], ["4", "4, good"], ["3", "3, fair"], ["2", "2, weak"], ["1", "1, poor"]] },
  { name: "recommend", label: "Would you hire this person?", type: "select", required: true, options: ANSWERS }, { name: "feedback", label: "What you saw", type: "textarea", wide: true, required: true }], onSubmit });

export async function hiringTab(view, jobId = "") {
  const [{ jobs }, { candidates }, c] = await Promise.all([view.get("/jobs"), view.get("/candidates"), view.get("/options")]);
  const shown = candidates.filter((x) => !jobId || x.job_id === jobId);
  const rejected = shown.filter((x) => x.stage === "rejected");
  const openJobs = jobs.filter((j) => j.status === "open");
  view.show(html`
    ${card("Positions", table([["Position", (j) => button(j.title, "filter", { id: j.id })], ["Number", (j) => html`${j.job_no}<div class="sub">${j.department}</div>`], ["Hired", (j) => `${j.hired} of ${j.openings}`, "num"], ["In progress", (j) => j.candidates, "num"], ["Needed by", (j) => date(j.needed_by)], ["Status", (j) => html`${badge(...JOB[j.status])}<div class="sub">${j.decision_note}</div>`],
      ["", (j) => html`${j.status === "requested" && can("hrms.approve") && html`${button("Approve", "approve", { id: j.id }, "primary")}${button("Reject", "reject", { id: j.id })}`}${["requested", "open"].includes(j.status) && button("Edit", "job", { id: j.id })}${j.status === "open" && button("Close", "close", { id: j.id })}`, "do"]],
    jobs, "Ask for a new position here. Once it is approved, add the people who apply."), { actions: button("New position", "job", {}, openJobs.length ? "" : "primary") })}
    ${jobs.length > 0 && card(jobId ? `Candidates for ${jobs.find((j) => j.id === jobId).title}` : "Candidates", html`<div class="board">${STAGES.map(([stage, title]) => { const list = shown.filter((x) => x.stage === stage); return html`<section><h4>${title}<span>${list.length}</span></h4>${list.map((x) =>
      html`<article data-act="open" data-args="${JSON.stringify({ id: x.id })}" tabindex="0" role="button"><b>${x.full_name}</b><div class="muted small">${x.job}</div><div class="muted small">${years(x.experience_years)}${x.rating && ` · ${x.rating} of 5`}</div></article>`)}</section>`; })}</div>`,
    { actions: html`${jobId && button("Show all", "filter", { id: "" })}${openJobs.length > 0 && button("Add candidate", "candidate", {}, "primary")}` })}
    ${rejected.length > 0 && card("Not taken", table([["Name", (x) => button(x.full_name, "open", { id: x.id })], ["Position", (x) => x.job], ["Applied", (x) => date(x.created_at)]], rejected))}`);
  view.actions = {
    filter: ({ id }) => view.go(hiringTab, id), open: ({ id }) => view.go(candidateScreen, id),
    approve: ({ id }) => view.post(`/jobs/${id}/decide`, { decision: "approved" }).then(view.reload),
    reject: ({ id }) => openForm({ title: "Reject this position", submit: "Reject", tone: "danger", fields: [{ name: "note", label: "Reason", required: true, wide: true }], onSubmit: (d) => view.post(`/jobs/${id}/decide`, { decision: "rejected", ...d }).then(view.reload) }),
    close: ({ id }) => confirmAction("Close this position?", "No more candidates can be added.", "Close position", () => view.post(`/jobs/${id}/decide`, { decision: "closed" }).then(view.reload)),
    job: ({ id }) => openForm({ title: id ? "Edit position" : "New position", values: jobs.find((j) => j.id === id), submit: id ? "Save" : "Send for approval", fields: [{ name: "title", label: "Job title", required: true }, { name: "openings", label: "How many people", type: "number", required: true, value: 1 }, { name: "department_id", label: "Department", type: "select", options: options(c.departments) },
      { name: "needed_by", label: "Needed by", type: "date" }, { name: "reason", label: "Why it is needed", wide: true }, { name: "description", label: "What the person will do", type: "textarea", wide: true }], onSubmit: (d) => (id ? view.put(`/jobs/${id}`, d) : view.post("/jobs", d)).then(view.reload) }),
    candidate: () => candidateForm(view, openJobs, null, (id) => view.go(candidateScreen, id), jobId),
  };
}

function candidateForm(view, jobs, old, after, jobId = "") {
  openForm({ title: old ? "Edit candidate" : "Add candidate", values: old || { job_id: jobId || jobs[0].id }, fields: [{ name: "full_name", label: "Name", required: true }, { name: "job_id", label: "Position", type: "select", required: true, options: old ? [[old.job_id, old.job]] : jobs.map((j) => [j.id, j.title]) }, { name: "phone", label: "Phone", type: "tel" }, { name: "email", label: "Email", type: "email" },
    { name: "source", label: "Came through", type: "select", options: SOURCES }, { name: "experience_years", label: "Years of experience", type: "number" }, { name: "current_employer", label: "Works at now" }, { name: "notice_days", label: "Notice, days", type: "number" },
    ...(!old || old.expected_ctc !== undefined ? [{ name: "expected_ctc", label: "Expected pay, a year", type: "number" }] : []), { name: "file", label: "Résumé", type: "file", accept: FILE_TYPES }, { name: "note", label: "Note", type: "textarea", wide: true }],
    onSubmit: async (d) => { const body = { ...d, file: await chosenFile(d.file) }; after((await (old ? view.put(`/candidates/${old.id}`, body) : view.post("/candidates", body))).id); } });
}

async function candidateScreen(view, id) {
  const [x, c] = await Promise.all([view.get(`/candidates/${id}`), view.get("/options")]);
  const open = !["hired", "rejected"].includes(x.stage);
  const offer = x.offers.find((o) => ["sent", "accepted"].includes(o.status));
  const run = can("hrms.payroll.run");
  const accepted = offer?.status === "accepted";
  view.show(html`
    ${card(x.full_name, facts([["Stage", badge({ hired: "ok", rejected: "rejected" }[x.stage] || "info", nameOf([...STAGES, ["rejected", "Not taken"]], x.stage))], ["Phone", x.phone], ["Email", x.email], ["Came through", nameOf(SOURCES, x.source)], ["Experience", years(x.experience_years)], ["Works at now", x.current_employer],
      ["Notice", x.notice_days ? `${x.notice_days} days` : ""], ["Expected pay, a year", x.expected_ctc ? money(x.expected_ctc) : ""], ["Note", x.note]]),
    { note: x.job, actions: html`${button("← Hiring", "back")}${x.has_file && button("Résumé", "resume")}${open && html`${button("Edit", "edit")}${x.stage === "applied" && button("Shortlist", "stage", { stage: "shortlisted" }, "primary")}${button("Not taken", "reject")}`}
      ${x.stage === "rejected" && button("Consider again", "stage", { stage: "applied" })}${accepted && x.stage !== "hired" && run && button("Hire", "hire", {}, "primary")}${x.employee_id && button("Employee record", "employee", {}, "primary")}` })}
    ${card("Interviews", table([["When", (i) => html`${dateTime(i.starts_at)}<div class="sub">${i.place}</div>`], ["Interviewer", (i) => i.interviewer], ["Result", (i) => (i.status === "done" ? html`${i.rating} of 5, would hire: ${nameOf(ANSWERS, i.recommend).toLowerCase()}<div class="sub">${i.feedback}</div>` : badge(i.status))],
      ["", (i) => i.status === "planned" && html`${button("Give feedback", "feedback", { row: i.id })}${button("Cancel interview", "noInterview", { row: i.id })}`, "do"]], x.interviews, "No interview is planned."), { actions: open && button("Plan interview", "interview", {}, x.stage === "shortlisted" ? "primary" : "") })}
    ${card("Offer", table([["Number", (o) => o.offer_no], ["Job title", (o) => o.designation], ["Joining", (o) => date(o.joining_on)], ["Valid until", (o) => date(o.valid_until)], ["Yearly pay", (o) => (o.annual_ctc ? money(o.annual_ctc) : ""), "num"], ["Status", (o) => badge(...OFFER[o.status])],
      ["", (o) => html`${o.salary && button("Letter", "letter", { row: o.id })}${o.status === "sent" && html`${button("Accepted", "answer", { row: o.id, answer: "accepted" })}${button("Declined", "answer", { row: o.id, answer: "declined" })}`}`, "do"]], x.offers, "No offer yet."), { actions: open && run && !accepted && button(offer ? "Change offer" : "Make an offer", "offer", {}, x.stage === "interview" ? "primary" : "") })}`);
  view.actions = {
    back: () => view.go(hiringTab), resume: () => view.get(`/candidates/${id}/file`).then(openStored), edit: () => candidateForm(view, [], x, view.reload), employee: () => view.jump("people", employeeScreen, x.employee_id),
    stage: ({ stage }) => view.post(`/candidates/${id}/move`, { stage }).then(view.reload),
    reject: () => openForm({ title: `Not taking ${x.full_name}`, submit: "Save", note: offer ? "The offer is withdrawn." : "", fields: [{ name: "note", label: "Reason, for your own record", wide: true }], onSubmit: (d) => view.post(`/candidates/${id}/move`, { stage: "rejected", ...d }).then(view.reload) }),
    interview: () => openForm({ title: "Plan interview", fields: [{ name: "interviewer_id", label: "Interviewer", type: "select", required: true, options: people(c), help: "They see it in My HR and can write feedback there" }, { name: "date", label: "Date", type: "date", required: true, value: today() }, { name: "time", label: "Time", type: "time", required: true }, { name: "place", label: "Place or video link" }], onSubmit: (d) => view.post(`/candidates/${id}/interviews`, d).then(view.reload) }),
    feedback: ({ row }) => feedbackForm((d) => view.post(`/interviews/${row}/finish`, d).then(view.reload)), noInterview: ({ row }) => view.post(`/interviews/${row}/finish`, { cancel: true }).then(view.reload),
    offer: async () => {
      const { structures } = await view.get("/structures");
      openForm({ title: "Make an offer", note: "The letter shows the monthly salary worked out from the yearly cost to company.", submit: "Make offer", values: offer || { designation: x.job, annual_ctc: x.expected_ctc || "" }, fields: [{ name: "designation", label: "Job title", required: true }, { name: "annual_ctc", label: "Cost to company, a year", type: "number", required: true }, { name: "joining_on", label: "Joining date", type: "date", required: true },
        { name: "valid_until", label: "Answer needed by", type: "date", required: true }, { name: "structure_id", label: "Pay structure", type: "select", required: true, value: structures[0]?.id, options: options(structures) },
        { name: "terms", label: "Terms in the letter", type: "textarea", wide: true, value: "Probation is six months. During probation either side can end the employment with 15 days' notice, and with one month's notice after that. The offer depends on your original documents." }], onSubmit: (d) => view.post(`/candidates/${id}/offers`, d).then(view.reload) });
    },
    answer: ({ row, answer }) => view.post(`/offers/${row}/answer`, { answer }).then(view.reload), letter: ({ row }) => letter(x, x.offers.find((o) => o.id === row)),
    hire: () => openForm({ title: `Hire ${x.full_name}`, note: "This creates the employee with the salary from the offer and starts the joining checklist.", submit: "Hire", fields: [{ name: "joined_on", label: "Joining date", type: "date", required: true, value: offer.joining_on }, { name: "manager_id", label: "Reports to", type: "select", options: people(c), blank: "No one" }, { name: "employment_type", label: "Type", type: "select", required: true, value: "probation", options: EMPLOYMENT }],
      onSubmit: async (d) => { const { employee_id: made } = await view.post(`/candidates/${id}/hire`, d); view.toast(`${x.full_name} is now an employee`); view.jump("people", employeeScreen, made); } }),
  };
}

function letter(x, o) {
  const s = o.salary;
  const rows = [...s.lines.filter((l) => l.when === "fixed" && l.kind !== "deduction").map((l) => [l.name, l.amount]), ["Gross pay", s.monthly_gross], ["Company's share to provident fund", s.employer_pf], ["Company's share to ESI", s.employer_esi]].filter(([, amount]) => amount);
  openSheet(html`<header><div><h2>${o.company}</h2><div>${o.company_address}</div></div><div style="text-align:right">${o.offer_no}<div>${date(o.created_at)}</div></div></header>
    <p>${x.full_name}</p><h3 style="margin:14px 0">Offer of employment as ${o.designation}</h3>
    <p>Dear ${x.full_name},</p><p style="margin-top:10px">We are pleased to offer you the position of ${o.designation}, starting on ${date(o.joining_on)}. Your cost to company is ${money(o.annual_ctc)} a year, made up each month as follows.</p>
    ${table([["Part", (r) => (r[0] === "Gross pay" ? html`<b>${r[0]}</b>` : r[0])], ["Monthly", (r) => money(r[1]), "num"]], rows)}
    <p style="margin-top:10px">Provident fund, ESI, professional tax and income tax are deducted from the gross pay where they apply.</p><p style="margin-top:10px;white-space:pre-line">${o.terms}</p>
    <p style="margin-top:10px">Please sign and return a copy by ${date(o.valid_until)}.</p>
    <div style="display:flex;justify-content:space-between;gap:30px;margin-top:46px"><div>For ${o.company}<div style="margin-top:34px">${o.signed_by}</div></div><div>Accepted<div style="margin-top:34px">${x.full_name}, date</div></div></div>`);
}
