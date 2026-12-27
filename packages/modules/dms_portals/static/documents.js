import { can } from "/js/api.js";
import { badge, button, card, confirmAction, date, dueNote, empty, facts, html, icon, openForm, table } from "/js/ui.js";
import { canPreview, previewFile, readFile, saveFile, size } from "./files.js";
import { recordPanel } from "./record.js";

const link = (label, act, data) => html`<button type="button" class="link" data-act="${act}" data-args="${JSON.stringify(data)}">${label}</button>`;
const expiry = (d) => d.expiry_date && html`${date(d.expiry_date)}${d.expiry_state && html`<span class="sub">${d.expiry_state === "expired" ? html`<span class="late">Expired</span>` : dueNote(d.expiry_date)}</span>`}`;
const tagList = (tags) => tags.map((t) => html`<button type="button" class="chip" data-act="tag" data-args="${JSON.stringify({ tag: t })}">${t}</button> `);

const COLUMNS = [
  ["Document", (d) => html`${link(d.title, "open", { id: d.id })}<span class="sub">${d.found ? html`“${d.found}”` : `${d.filename}, ${size(d.size)}`}</span>`],
  ["Folder", (d) => d.folder],
  ["Tags", (d) => tagList(d.tags)],
  ["Valid until", expiry],
  ["Changed", (d) => html`${date(d.updated_at)}<span class="sub">${d.added_by}${d.current_version > 1 && `, version ${d.current_version}`}</span>`],
];

const roleName = (r) => r.replace(/([a-z]|HR)([A-Z])/g, "$1 $2");

/** Folders as a flat list in tree order: [{ ...folder, depth, path }] */
function tree(folders, parent = null, depth = 0, path = "") {
  const known = new Set(folders.map((f) => f.id));
  return folders.filter((f) => (known.has(f.parent_id) ? f.parent_id : null) === parent)
    .flatMap((f) => [{ ...f, depth, path: path + f.name }, ...tree(folders, f.id, depth + 1, `${path}${f.name} / `)]);
}

const folderField = (folders) => ({ name: "folder_id", label: "Folder", type: "select", required: true, options: tree(folders).map((f) => [f.id, f.path]) });
const DETAILS = [
  { name: "tags", label: "Tags", placeholder: "licence, renewal", help: "Words to find it by, with commas between" },
  { name: "expiry_date", label: "Valid until", type: "date", help: "We remind you 30 days before" },
  { name: "description", label: "About this document", type: "textarea", wide: true },
];

export async function libraryTab(view, args = {}) {
  if (view.query.open) {
    const id = view.query.open;
    view.query.open = "";
    return view.go(documentScreen, { id });
  }
  const [{ folders, roles }, { documents }] = await Promise.all([view.get("/folders"), view.get(`/documents?${new URLSearchParams({ folder: args.folder || "", tag: args.tag || "" })}`)]);
  const here = folders.find((f) => f.id === args.folder);
  const admin = can("dms.admin");
  const list = (docs, none) => table(COLUMNS, docs, { empty: none });
  const add = can("dms.write") && button("Add document", "add", {}, "primary");
  view.show(html`<div class="library">
    <nav class="folders card" aria-label="Folders">
      <button type="button" class="${!here && !args.tag && "active"}" data-act="folder">${icon("folder")}All documents</button>
      ${tree(folders).map((f) => html`<button type="button" class="${f.id === args.folder && "active"}" style="--depth:${f.depth}" data-act="folder" data-args="${JSON.stringify({ folder: f.id })}">${icon(f.roles.length ? "shield" : "folder")}<span>${f.name}</span>${f.documents > 0 && html`<span class="count">${f.documents}</span>`}</button>`)}
      ${can("dms.write") && html`<button type="button" class="new" data-act="newFolder">${icon("plus")}New folder</button>`}
    </nav>
    <div>${card(args.tag ? `Tagged “${args.tag}”` : here ? here.name : "All documents", html`
      <div class="table-tools"><label class="search">${icon("search")}<span class="sr-only">Search</span><input type="search" data-words placeholder="Search titles, tags and inside files"></label></div>
      <div data-list>${list(documents, empty(here ? "This folder is empty." : "No documents yet. Keep licences, drawings, contracts and price lists here, and we'll remind you before they expire.", ""))}</div>
      ${can("dms.write") && html`<p class="muted small mt-12 drop-hint">You can also drop files here to add them.</p>`}`,
    { actions: html`${here && admin && html`${button("Change folder", "editFolder")}`}${add}`, note: here?.roles.length ? `Only for ${here.roles.map(roleName).join(", ")} and administrators` : "" })}</div></div>`);

  // Search on the server, because it also looks inside the files.
  const words = view.root.querySelector("[data-words]");
  let timer;
  words.oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const typed = words.value;
      const found = await view.maybe(`/documents?${new URLSearchParams({ q: typed, folder: args.folder || "", tag: args.tag || "" })}`);
      if (found && view.current() && words.value === typed) view.root.querySelector("[data-list]").innerHTML = html`${list(found.documents, `Nothing matches${here ? " in this folder" : ""}.`)}`;
    }, 250);
  };
  if (can("dms.write")) dropFiles(view, async (files) => {
    const folder = args.folder || tree(folders)[0].id;
    for (const file of files) await view.post("/documents", { ...(await readFile(file)), folder_id: folder });
    view.toast(`${files.length === 1 ? files[0].name : `${files.length} files`} added to ${folders.find((f) => f.id === folder).name}`);
    await view.go(libraryTab, { folder });
  });

  const roleFields = admin ? [{ heading: "Who may open it? Tick none to let everyone who can use documents open it." }, ...roles.map((r, i) => ({ name: `role${i}`, label: roleName(r), type: "checkbox" }))] : [];
  const folderForm = (data) => ({ name: data.name, parent_id: data.parent_id, roles: roles.filter((_, i) => data[`role${i}`]) });
  view.actions = {
    ...documentActions(view),
    folder: ({ folder }) => view.go(libraryTab, { folder }),
    add: () => openForm({
      title: "Add a document", submit: "Add document",
      fields: [{ name: "file", label: "File", type: "file", wide: true, help: "Up to 15 MB" }, { name: "title", label: "Title", placeholder: "Taken from the file name if left empty" }, folderField(folders), ...DETAILS],
      values: { folder_id: args.folder, tags: args.tag },
      onSubmit: async ({ file, ...d }) => {
        await view.post("/documents", { ...d, ...(await readFile(file)) });
        view.toast("Document added");
        await view.go(libraryTab, { folder: d.folder_id });
      },
    }),
    newFolder: () => openForm({
      title: "New folder", submit: "Make folder",
      fields: [{ name: "name", label: "Name", required: true }, { ...folderField(folders), name: "parent_id", label: "Inside", required: false, blank: "On its own" }, ...roleFields], values: { parent_id: args.folder },
      onSubmit: async (d) => view.go(libraryTab, { folder: (await view.post("/folders", folderForm(d))).id }),
    }),
    editFolder: () => openForm({
      title: here.name, fields: [{ name: "name", label: "Name", required: true, wide: true }, ...roleFields, { heading: "Remove" }, { name: "remove", label: "Remove this folder. It must be empty.", type: "checkbox", wide: true }],
      values: { name: here.name, ...Object.fromEntries(roles.map((r, i) => [`role${i}`, here.roles.includes(r)])) },
      onSubmit: async (d) => {
        if (d.remove) await view.post(`/folders/${here.id}/delete`);
        else await view.put(`/folders/${here.id}`, folderForm(d));
        await view.go(libraryTab, { folder: d.remove ? "" : here.id });
      },
    }),
  };
}

function dropFiles(view, run) {
  const zone = view.root.querySelector(".library .card:not(.folders)");
  zone.ondragover = (e) => { e.preventDefault(); zone.classList.add("is-over"); };
  zone.ondragleave = (e) => { if (!zone.contains(e.relatedTarget)) zone.classList.remove("is-over"); };
  zone.ondrop = (e) => {
    e.preventDefault();
    zone.classList.remove("is-over");
    const files = [...e.dataTransfer.files];
    if (files.length) run(files).catch((err) => view.toast(err.message, "error"));
  };
}

const documentActions = (view) => ({
  open: ({ id }) => view.go(documentScreen, { id }),
  tag: ({ tag }) => view.jump("all", libraryTab, { tag }),
});

export async function renewalsTab(view) {
  const { documents } = await view.get("/documents?expiring=1");
  const rows = documents.sort((a, b) => a.expiry_date.localeCompare(b.expiry_date));
  view.show(card("Expired, or expiring within 30 days", table(COLUMNS, rows, { empty: empty("Nothing needs renewing. Give licences, insurance and certificates a date, and they show up here in time.", "", "check"), export: "Renewals" }),
    { note: "When you have the renewed copy, add it as a new version with its new date." }));
  view.actions = documentActions(view);
}

export async function archiveTab(view) {
  const { documents } = await view.get("/documents?status=archived");
  view.show(card("Archived documents", table(COLUMNS, documents, { empty: "Nothing is archived.", search: "Find in the archive" }), { note: "Kept with all their versions, but out of the library and the portals." }));
  view.actions = documentActions(view);
}

async function documentScreen(view, { id }) {
  const d = await view.get(`/documents/${id}`);
  const portal = can("dms.portal");
  const edit = d.can_edit;
  const show = canPreview(d.content_type) && d.size < 8 * 1024 * 1024;
  view.show(html`<section class="card"><div class="card-head"><div><h3>${d.title}</h3><p>${d.filename}, ${size(d.size)}</p></div>
      <div class="actions">${button("All documents", "back")}${button("Download", "download", {})}${edit && html`${button("Edit details", "edit")}${button(d.status === "active" ? "Archive" : "Restore", "archive")}${button("New version", "version", {}, "primary")}`}</div></div>
      ${d.description && html`<p>${d.description}</p>`}
      ${facts([["Folder", d.folder], ["Version", d.current_version], ["Valid until", expiry(d)], ["Tags", d.tags.length > 0 && tagList(d.tags)], ["Status", d.status === "archived" && badge("archived")]])}
      ${!d.searchable && html`<p class="muted small">Search finds this file by its title, tags and description, not by the words inside it.</p>`}</section>
    <div class="grid-main"><div>
      ${show && html`<section class="card" data-preview><div class="loading"></div></section>`}
      ${card("Versions", table([
        ["Version", (v) => v.version], ["File", (v) => html`${v.filename}<span class="sub">${size(v.size)}</span>`], ["What changed", (v) => v.note || "–"], ["Added", (v) => html`${date(v.created_at)}<span class="sub">${v.added_by}</span>`],
        ["", (v) => button("Download", "download", { version: v.version }), "do"]], d.versions), { note: "Every version is kept." })}
    </div><div>
      ${card("Belongs to", d.records.length ? html`<ul class="plain">${d.records.map((r) => html`<li><a href="${r.link}">${r.label} ${r.number}</a>${r.name && html` <span class="muted">${r.name}</span>`}${edit && html` ${button("Remove", "unlink", { entity_type: r.type, entity_id: r.id }, "ghost")}`}</li>`)}</ul>`
        : html`<p class="muted">Not linked to an order, invoice, item or anyone yet.</p>`, { actions: edit && button("Link", "link") })}
      ${portal && card("Shared outside", d.shares.length ? html`<ul class="plain">${d.shares.map((s) => html`<li>${s.name} <span class="muted">${s.party_kind}</span> ${button("Stop", "unshare", { party_kind: s.party_kind, party_id: s.party_id }, "ghost")}</li>`)}</ul>`
        : html`<p class="muted">Only people in your company can open it.</p>`, { actions: d.status === "active" && button("Share", "share") })}
      <section class="card"><h3>Notes</h3><div data-notes></div></section>
    </div></div>`);
  const file = (version) => view.get(`/documents/${id}/file${version ? `?version=${version}` : ""}`);
  recordPanel(view.root.querySelector("[data-notes]"), "document", id).catch((err) => view.toast(err.message, "error"));
  if (show) file().then((f) => { if (view.current()) view.root.querySelector("[data-preview]").innerHTML = previewFile(f); }).catch(() => view.root.querySelector("[data-preview]")?.remove());

  view.actions = {
    ...documentActions(view),
    back: () => view.jump("all", libraryTab, { folder: d.folder_id }),
    download: async ({ version }) => saveFile(await file(version)),
    version: () => openForm({
      title: "Add a new version", note: `${d.title} is at version ${d.current_version}. Older versions are kept.`, submit: "Add version",
      fields: [{ name: "file", label: "File", type: "file", wide: true }, { name: "note", label: "What changed", wide: true }, ...(d.expiry_date ? [{ name: "expiry_date", label: "Valid until", type: "date" }] : [])], values: { expiry_date: d.expiry_date },
      onSubmit: async ({ file: f, note, expiry_date }) => {
        await view.post(`/documents/${id}/versions`, { ...(await readFile(f)), note });
        if (d.expiry_date && expiry_date !== d.expiry_date) await view.put(`/documents/${id}`, { ...current(d), expiry_date });
        await view.reload();
      },
    }),
    edit: async () => {
      const { folders } = await view.get("/folders");
      openForm({ title: "Edit details", fields: [{ name: "title", label: "Title", required: true }, folderField(folders), ...DETAILS], values: current(d), onSubmit: (data) => view.put(`/documents/${id}`, data).then(view.reload) });
    },
    archive: () => (d.status === "archived" ? view.post(`/documents/${id}/status`, { status: "active" }).then(view.reload)
      : confirmAction(`Archive ${d.title}?`, "It leaves the library and the portals. You can restore it at any time.", "Archive", () => view.post(`/documents/${id}/status`, { status: "archived" }).then(view.reload))),
    link: () => linkForm(view, id),
    unlink: (r) => view.post(`/documents/${id}/unlink`, r).then(view.reload),
    share: () => shareForm(view, d),
    unshare: (s) => view.post(`/documents/${id}/unshare`, s).then(view.reload),
  };
}

const current = (d) => ({ title: d.title, folder_id: d.folder_id, tags: d.tags.join(", "), expiry_date: d.expiry_date, description: d.description });

async function linkForm(view, id) {
  const { types } = await view.get("/record-types");
  let kind = types[0]?.type;
  const fill = async (scope) => {
    const { records } = await view.get(`/records?${new URLSearchParams({ type: kind, q: scope.querySelector("[name=q]").value })}`);
    scope.querySelector("[name=entity_id]").innerHTML = html`${records.length ? "" : html`<option value="">Nothing found</option>`}${records.map((r) => html`<option value="${r.id}">${r.number}${r.name && `, ${r.name}`}</option>`)}`;
  };
  const dialog = openForm({
    title: "Link to a record", note: "Everyone who can see the record can then open this document from it.", submit: "Link",
    fields: [{ name: "entity_type", label: "Kind", type: "select", required: true, options: types.map((t) => [t.type, t.label]) }, { name: "q", label: "Find", placeholder: "Number or name" }, { name: "entity_id", label: "Record", type: "select", required: true, options: [], wide: true }],
    values: { entity_type: kind },
    onChange: (name, scope) => {
      if (name === "entity_type") kind = scope.querySelector("[name=entity_type]").value;
      if (name !== "entity_id") return fill(scope);
    },
    onSubmit: (data) => view.post(`/documents/${id}/links`, data).then(view.reload),
  });
  dialog.querySelector("[name=q]").addEventListener("input", () => fill(dialog));
  await fill(dialog);
}

async function shareForm(view, d) {
  const { customers, suppliers, settings } = await view.get("/portals/accounts");
  const shared = new Set(d.shares.map((s) => s.party_id));
  const options = [...customers.map((p) => [`customer:${p.id}`, `${p.name} (customer)`]), ...suppliers.map((p) => [`supplier:${p.id}`, `${p.name} (supplier)`])].filter(([v]) => !shared.has(v.split(":")[1]));
  openForm({
    title: "Share outside", submit: "Share",
    note: `They see the newest version on their portal and nothing else.${settings.customer_on || settings.supplier_on ? "" : " The portals are switched off at the moment."}`,
    fields: [{ name: "party", label: "Share with", type: "select", required: true, wide: true, options }],
    onSubmit: ({ party }) => { const [party_kind, party_id] = party.split(":"); return view.post(`/documents/${d.id}/share`, { party_kind, party_id }).then(view.reload); },
  });
}
