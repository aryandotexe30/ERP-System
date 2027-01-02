// "Notes and files" of one record or document: comments with @mentions, and attachments.
import { api, toast } from "/js/api.js";
import { confirmAction, dateTime, html, icon, openForm } from "/js/ui.js";
import { MAX_FILE, readFile, saveFile, size } from "./files.js";

const BASE = "/api/v1/dms";
const get = (path) => api(BASE + path);
const send = (path, body, method = "POST") => api(BASE + path, { method, body: JSON.stringify(body) });
let people;

const commentMarkup = (c) => html`<li class="${c.mine && "mine"}"><div class="by"><b>${c.author}</b> ${dateTime(c.created_at)}${c.edited && !c.deleted && ", edited"}</div>
  ${c.deleted ? html`<p class="muted">Removed</p>` : html`<p>${withNames(c)}</p>`}
  ${c.mine && !c.deleted && html`<button type="button" class="link small" data-do="edit" data-id="${c.id}">Edit</button> <button type="button" class="link small" data-do="remove" data-id="${c.id}">Remove</button>`}</li>`;

/** The comment with each mentioned name in bold. */
function withNames(c) {
  const names = c.mentions.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).sort((a, b) => b.length - a.length);
  if (!names.length) return c.body;
  return c.body.split(new RegExp(`(@(?:${names.join("|")}))`, "i")).map((part, i) => (i % 2 ? html`<b class="at">${part}</b>` : part));
}

/** Offer names while someone types @. */
function mentions(box, list) {
  const word = () => /(?:^|\s)@([^@\n]{0,40})$/.exec(box.value.slice(0, box.selectionStart));
  const draw = () => {
    const typed = word()?.[1].toLowerCase();
    const found = typed === undefined ? [] : people.filter((p) => p.name.toLowerCase().includes(typed)).slice(0, 6);
    list.innerHTML = html`${found.map((p) => html`<button type="button" class="chip" data-name="${p.name}">${p.name}</button>`)}`;
  };
  box.addEventListener("input", draw);
  list.addEventListener("click", (e) => {
    const name = e.target.closest("[data-name]")?.dataset.name;
    if (!name) return;
    const at = box.selectionStart - word()[1].length;
    const after = box.value.slice(box.selectionStart);
    box.value = `${box.value.slice(0, at)}${name} ${after}`;
    list.innerHTML = "";
    box.focus();
    box.selectionStart = box.selectionEnd = at + name.length + 1;
  });
}

/** Fill `host` with the panel. Returns the record it shows. */
export async function recordPanel(host, type, id) {
  const where = new URLSearchParams({ type, id });
  const [{ record, comments, documents }, team] = await Promise.all([get(`/record?${where}`), people ? { people } : get("/people")]);
  people = team.people;
  const files = record.type !== "document";
  host.innerHTML = html`<div class="talk-box">
    ${files && html`<div class="attached">${documents.map((d) => html`<span class="file">${icon("folder")}<button type="button" class="link" data-do="download" data-id="${d.id}">${d.title}</button><span class="muted small">${size(d.size)}</span></span>`)}
      <label class="btn sm">${icon("plus")}Attach a file<input type="file" class="sr-only" data-attach></label></div>`}
    ${comments.length ? html`<ol class="talk">${comments.map(commentMarkup)}</ol>` : html`<p class="muted">No notes yet. Write one below. Type @ and a name to tell someone.</p>`}
    <form><label><span class="sr-only">Write a note</span><textarea name="body" rows="2" placeholder="Write a note. Type @ to tell someone." required></textarea></label>
      <div class="chips" aria-label="People"></div><button class="btn btn-primary">Add note</button></form></div>`;
  const again = () => recordPanel(host, type, id);
  const told = ({ not_told: names }) => names.length && toast(`${names.join(", ")} can't open this, so they were not told`, "error");
  const form = host.querySelector("form");
  mentions(form.body, host.querySelector(".chips"));

  form.onsubmit = async (e) => {
    e.preventDefault();
    const submit = form.querySelector(".btn");
    submit.disabled = true;
    try {
      const res = await send("/comments", { entity_type: type, entity_id: id, body: form.body.value });
      await again();
      told(res);
    } catch (err) {
      toast(err.message, "error");
      submit.disabled = false;
    }
  };
  host.querySelector(".talk-box").onclick = async (e) => {
    const el = e.target.closest("[data-do]");
    if (!el) return;
    const comment = comments.find((c) => c.id === el.dataset.id);
    if (el.dataset.do === "edit") {
      openForm({ title: "Edit your note", fields: [{ name: "body", label: "Note", type: "textarea", wide: true, required: true }], values: comment, onSubmit: (d) => send(`/comments/${comment.id}`, d, "PUT").then(async (res) => { await again(); told(res); }) });
    } else if (el.dataset.do === "remove") {
      confirmAction("Remove this note?", "Others will see that a note was removed.", "Remove", () => send(`/comments/${comment.id}/delete`, {}).then(again));
    } else {
      get(`/documents/${el.dataset.id}/file`).then(saveFile).catch((err) => toast(err.message, "error"));
    }
  };
  const attach = host.querySelector("[data-attach]");
  if (attach) attach.onchange = async () => {
    try {
      await send("/documents", { ...(await readFile(attach.files[0], MAX_FILE)), entity_type: type, entity_id: id });
      await again();
      toast("File attached");
    } catch (err) {
      toast(err.message, "error");
      attach.value = "";
    }
  };
  return record;
}

/** The panel in a dialog, opened from any record's screen. */
export async function openRecord(type, id) {
  const dialog = document.createElement("dialog");
  dialog.innerHTML = html`<div class="dialog-head"><h3>Notes and files</h3></div><div class="dialog-body"><div class="loading"></div></div><div class="dialog-foot"><button type="button" class="btn">Close</button></div>`;
  document.body.append(dialog);
  dialog.addEventListener("close", () => dialog.remove());
  dialog.querySelector(".dialog-foot .btn").onclick = () => dialog.close();
  dialog.showModal();
  try {
    const record = await recordPanel(dialog.querySelector(".dialog-body"), type, id);
    dialog.querySelector("h3").textContent = `${record.label} ${record.number}`;
  } catch (err) {
    dialog.querySelector(".dialog-body").innerHTML = html`<div class="error-box" role="alert">${err.message}</div>`;
  }
}
