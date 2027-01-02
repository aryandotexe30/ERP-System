import { badge, button, card, confirmAction, date, dueNote, html, money, openForm, openSheet, table, today } from "/js/ui.js";
import { FILE_TYPES, chosenFile, nameOf, openStored, people } from "./shared.js";

export const DOCUMENTS = [["aadhaar", "Aadhaar"], ["pan", "PAN"], ["photo", "Photo"], ["address", "Address proof"], ["education", "Education"], ["experience", "Earlier job"], ["contract", "Contract"], ["licence", "Licence"], ["medical", "Medical"], ["visa", "Visa or permit"],
  ["bank", "Bank"], ["letter", "Letter"], ["certificate", "Certificate"], ["other", "Other"]];
const ASSETS = [["laptop", "Laptop"], ["phone", "Phone"], ["sim", "SIM card"], ["vehicle", "Vehicle"], ["tools", "Tools"], ["uniform", "Uniform"], ["id_card", "ID card"], ["keys", "Keys"], ["furniture", "Furniture"], ["other", "Other"]];
const ASSET_STATUS = { available: ["ok", "In store"], issued: ["info", "Given out"], repair: ["pending", "In repair"], retired: ["draft", "Not used any more"] };

export function addDocument(save, own = false, old = null) {
  openForm({
    title: old ? `Renew ${old.name}` : "Add document", values: old ? { kind: old.kind, name: old.name, number: old.number } : {}, submit: old ? "Save the new one" : "Save", note: old ? "The old one is removed." : "",
    fields: [{ name: "kind", label: "Type", type: "select", required: true, options: DOCUMENTS }, { name: "name", label: "Name", required: true, placeholder: "Driving licence" }, { name: "number", label: "Number", help: "For Aadhaar, only the last four digits" }, { name: "expires_on", label: "Valid until", type: "date", help: "You are reminded 60 days before" },
      { name: "file", label: "Photo, PDF or Word file, up to 5 MB", type: "file", accept: FILE_TYPES }, ...(own ? [] : [{ name: "shared", label: "The employee can see it in My HR", type: "checkbox", value: true }])],
    onSubmit: async (d) => save({ ...d, file: await chosenFile(d.file), replaces: old?.id }),
  });
}

/** Documents, checklists, company things and training of one person. */
export function fileCards(e, file) {
  const kinds = [["joining", "Joining checklist"], ["leaving", "Leaving checklist"]];
  return html`
    ${kinds.map(([kind, title]) => { const steps = file.tasks.filter((t) => t.kind === kind); return steps.length > 0 && card(title, table([["Step", (t) => t.title], ["Due", (t) => html`${date(t.due_on)}${!t.done_on && html`<div class="sub">${dueNote(t.due_on)}</div>`}`], ["Status", (t) => (t.done_on ? badge("done") : badge("open"))],
      ["", (t) => button(t.done_on ? "Undo" : "Done", "task", { task: t.id, done: !t.done_on }), "do"]], steps), { note: `${steps.filter((t) => t.done_on).length} of ${steps.length} steps are done` }); })}
    ${card("Documents", table([["Document", (d) => html`${d.name}<div class="sub">${nameOf(DOCUMENTS, d.kind)}${!d.shared && ", only for HR"}</div>`], ["Number", (d) => d.number], ["Valid until", (d) => html`${date(d.expires_on)}${d.expires_on && html`<div class="sub ${d.expires_on < today() && "late"}">${d.expires_on < today() ? "Run out" : dueNote(d.expires_on)}</div>`}`],
      ["", (d) => html`${d.has_file && button("Open", "docOpen", { doc: d.id })}${d.expires_on && button("Renew", "docRenew", { doc: d })}${button("Remove", "docRemove", { doc: d.id })}`, "do"]], file.documents, "Keep ID proofs, contracts and licences here. You are reminded before they run out."),
    { actions: html`${button("Add document", "docAdd")}${!file.tasks.some((t) => t.kind === "joining") && !e.exit_date && button("Start joining checklist", "joining")}` })}
    <div class="grid-2">${card("Company things", table([["Item", (a) => html`${a.name}<div class="sub">${a.asset_no}</div>`], ["Serial number", (a) => a.serial_no], ["", (a) => button("Take back", "takeBack", { asset: a.id }), "do"]], file.assets, "Nothing is given to this person."), { actions: button("Give something", "give") })}
    ${card("Training", table([["Training", (t) => t.title], ["Date", (t) => date(t.held_on)], ["Status", (t) => badge(t.status === "invited" ? "planned" : t.status)], ["Valid until", (t) => date(t.expires_on)]], file.trainings, "No training yet."))}</div>`;
}

const takeBack = (view, asset) => openForm({ title: "Take back", submit: "Take back", fields: [{ name: "date", label: "Date", type: "date", required: true, value: today() }, { name: "note", label: "Condition" }, { name: "damaged", label: "It needs repair", type: "checkbox" }],
  onSubmit: (d) => view.post(`/assets/${asset}/move`, { action: "take_back", ...d }).then(view.reload) });

export function fileActions(view, e) {
  const add = (old) => addDocument((d) => view.post(`/employees/${e.id}/documents`, d).then(view.reload), false, old);
  return {
    task: ({ task, done }) => view.post(`/tasks/${task}`, { done }).then(view.reload), joining: () => view.post(`/employees/${e.id}/checklist`, { kind: "joining" }).then(view.reload),
    docAdd: () => add(null), docRenew: ({ doc }) => add(doc), docOpen: ({ doc }) => view.get(`/documents/${doc}/file`).then(openStored),
    docRemove: ({ doc }) => confirmAction("Remove this document?", "The file is deleted and cannot be brought back.", "Remove", () => view.post(`/documents/${doc}/remove`).then(view.reload)),
    takeBack: ({ asset }) => takeBack(view, asset),
    give: async () => {
      const { assets } = await view.get("/assets");
      const free = assets.filter((a) => a.status === "available");
      if (!free.length) { view.toast("Nothing is in store. Add it on the Assets tab first", "error"); return; }
      openForm({ title: `Give something to ${e.full_name}`, submit: "Give", fields: [{ name: "asset", label: "Item", type: "select", required: true, options: free.map((a) => [a.id, `${a.name}, ${a.asset_no}`]) }, { name: "date", label: "Date", type: "date", required: true, value: today() }, { name: "note", label: "Condition" }],
        onSubmit: ({ asset, ...d }) => view.post(`/assets/${asset}/move`, { action: "give", employee_id: e.id, ...d }).then(view.reload) });
    },
  };
}

export async function assetsTab(view) {
  const [{ assets }, c] = await Promise.all([view.get("/assets"), view.get("/options")]);
  view.show(card("Company things", table([["Item", (a) => button(a.name, "history", { id: a.id })], ["Type", (a) => nameOf(ASSETS, a.category)], ["Numbers", (a) => html`${a.asset_no}<div class="sub">${a.serial_no}</div>`], ["Value", (a) => (a.value ? money(a.value) : ""), "num"], ["Status", (a) => badge(...ASSET_STATUS[a.status])],
    ["With", (a) => a.holder && html`${a.holder}<div class="sub">since ${date(a.since)}</div>`],
    ["", (a) => html`${a.status === "available" && button("Give", "give", { id: a.id })}${a.status === "issued" && button("Take back", "back", { id: a.id })}${button("Edit", "edit", { id: a.id })}`, "do"]],
  assets, { empty: "List laptops, phones, tools and ID cards, and see who has them. When someone leaves, you are told what is still with them.", search: "Find an item or person", export: "Company things" }), { actions: button("Add item", "edit", {}, "primary") }));
  const move = (id, body) => view.post(`/assets/${id}/move`, body).then(view.reload);
  view.actions = {
    back: ({ id }) => takeBack(view, id),
    give: ({ id }) => openForm({ title: "Give to", submit: "Give", fields: [{ name: "employee_id", label: "Person", type: "select", required: true, options: people(c) }, { name: "date", label: "Date", type: "date", required: true, value: today() }, { name: "note", label: "Condition" }], onSubmit: (d) => move(id, { action: "give", ...d }) }),
    edit: ({ id }) => {
      const old = assets.find((a) => a.id === id);
      const states = old && old.status !== "issued" ? [{ name: "state", label: "Status", type: "select", required: true, value: { available: "available", repair: "repair", retired: "retire" }[old.status], options: [["available", "In store"], ["repair", "In repair"], ["retire", "Not used any more"]] }] : [];
      openForm({ title: old ? "Edit item" : "Add item", values: old, fields: [{ name: "name", label: "Name", required: true, placeholder: "Dell laptop" }, { name: "category", label: "Type", type: "select", required: true, options: ASSETS }, { name: "serial_no", label: "Serial number" }, { name: "bought_on", label: "Bought on", type: "date" },
        { name: "value", label: "Value", type: "number" }, ...states, { name: "note", label: "Note", wide: true }], onSubmit: async ({ state, ...d }) => {
        await (id ? view.put(`/assets/${id}`, d) : view.post("/assets", d));
        if (state && state !== states[0].value) await view.post(`/assets/${id}/move`, { action: state });
        view.reload();
      } });
    },
    history: async ({ id }) => {
      const { moves } = await view.get(`/assets/${id}/history`);
      const a = assets.find((x) => x.id === id);
      openSheet(html`<header><div><h2>${a.name}</h2><div>${a.asset_no} ${a.serial_no}</div></div></header>${table([["Person", (m) => m.full_name], ["Given", (m) => html`${date(m.issued_on)}<div class="sub">${m.issue_note}</div>`], ["Returned", (m) => (m.returned_on ? html`${date(m.returned_on)}<div class="sub">${m.return_note}</div>` : "Still has it")]], moves, "It has not been given to anyone yet.")}`);
    },
  };
}
