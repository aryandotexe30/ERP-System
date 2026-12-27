import { STYLES, badge, button, html, money, openForm, qty, table, words } from "./kit.js";
import { jobWorkTab } from "./jobwork.js";
import { renderKiosk } from "./kiosk.js";
import { planningTab } from "./planning.js";

const BASE = "/api/v1/manufacturing";
const TABS = [
  ["orders", "Work orders", ordersTab],
  ["planning", "Planning", planningTab],
  ["jobwork", "Job work", jobWorkTab],
  ["boms", "BOMs & recipes", bomsTab],
  ["changes", "Change notes", changesTab],
  ["resources", "Work centers & routings", resourcesTab],
  ["reports", "WIP & efficiency", reportsTab],
];

export function render(container, ctx) {
  container.innerHTML = "";
  if (!document.getElementById("mfg-styles")) {
    const style = document.createElement("style");
    style.id = "mfg-styles";
    style.textContent = STYLES;
    document.head.append(style);
  }
  const root = document.createElement("div");
  container.append(root);
  const kiosk = ctx.module?.id === "manufacturing_kiosk";
  open(root, ctx, kiosk ? renderKiosk : TABS[0][2], kiosk ? null : TABS[0][0]);
}

/** Draw a screen. Each draw gets its own view object, so a slow answer never overwrites a newer screen. */
async function open(root, ctx, screen, tab, args) {
  const token = (root.mfgToken = Symbol("view"));
  const get = (path) => ctx.api(BASE + path);
  const send = (method) => (path, body = {}) => ctx.api(BASE + path, { method, body: JSON.stringify(body) });
  const view = {
    root, get, post: send("POST"), put: send("PUT"), api: ctx.api, toast: ctx.toast, actions: {},
    current: () => root.mfgToken === token,
    reload: () => open(root, ctx, screen, tab, args),
    go: (next, nextArgs) => open(root, ctx, next, tab, nextArgs),
    show(body) {
      if (!view.current()) return;
      const tabs = tab && html`<div class="tabs" role="tablist">${TABS.map(([id, label]) =>
        html`<button type="button" role="tab" aria-selected="${id === tab}" class="tab ${id === tab && "active"}" data-tab="${id}">${label}</button>`)}</div>`;
      root.innerHTML = html`${tabs}${body}`;
    },
  };
  root.onclick = async (e) => {
    const tabButton = e.target.closest("[data-tab]");
    if (tabButton) {
      const [id, , next] = TABS.find(([t]) => t === tabButton.dataset.tab);
      open(root, ctx, next, id);
      return;
    }
    const el = e.target.closest("[data-act]");
    if (!el) return;
    el.disabled = true;
    try {
      await view.actions[el.dataset.act](JSON.parse(el.dataset.args));
    } catch (err) {
      ctx.toast(err.message);
    } finally {
      el.disabled = false;
    }
  };
  if (!root.innerHTML) view.show(html`<p class="muted">Loading…</p>`);
  try {
    await screen(view, args);
  } catch (err) {
    view.show(html`<div class="error-box">${err.message}</div>`);
  }
}

const itemOptions = async (view) => (await view.api("/api/v1/inventory/items")).items.map((i) => [i.id, `${i.sku} · ${i.name} (${i.uom})`]);
const itemCell = (r) => html`${r.item_name} <span class="muted small">${r.sku}</span>`;

// ── Work orders ─────────────────────────────────────────────────────────
async function ordersTab(view) {
  const [{ work_orders: orders }, { boms }] = await Promise.all([view.get("/work-orders"), view.get("/boms")]);
  const open_ = orders.filter((o) => ["released", "in_progress"].includes(o.status));
  const today = new Date().toLocaleDateString("en-CA");
  const late = open_.filter((o) => o.due_date < today);
  const makeable = new Map(boms.filter((b) => b.status === "active" && !b.is_phantom).map((b) => [b.item_id, `${b.sku} · ${b.item_name}`]));
  view.show(html`
    <div class="kpi-grid">
      ${[["On the shop floor", open_.length], ["Not yet released", orders.filter((o) => o.status === "draft").length], ["Overdue", late.length],
        ["Value in progress", money(orders.reduce((sum, o) => sum + o.wip_value, 0))]]
        .map(([label, value]) => html`<div class="kpi-card"><div class="kpi-label">${label}</div><div class="kpi-value">${value}</div></div>`)}
    </div>
    <div class="card">
      <div class="row between mb-12"><h3>Work orders</h3>
        ${makeable.size ? button("New work order", "create", {}, "primary") : html`<span class="muted small">Add an active BOM first</span>`}</div>
      ${table([
        ["Order", (o) => button(o.wo_no, "view", { id: o.id })],
        ["Item", itemCell],
        ["Made", (o) => html`${qty(o.qty_received)} / ${qty(o.qty_planned)} ${o.uom}`, "num"],
        ["Rejected", (o) => qty(o.qty_rejected), "num"],
        ["Due", (o) => html`${o.due_date} ${late.includes(o) && badge("overdue")}`],
        ["In progress", (o) => money(o.wip_value), "num"],
        ["Status", (o) => badge(o.status)],
      ], orders, "No work orders yet.")}
    </div>
    ${!boms.length && html`<div class="card"><h3>New here?</h3><p class="muted small mb-12">Load a small pump factory to click through. It adds sample items, stock and ledger entries to this company, and there is no undo button.</p>${button("Load sample data", "sample")}</div>`}`);
  view.actions = {
    view: ({ id }) => view.go(orderScreen, id),
    sample: async () => {
      await view.post("/sample-data");
      view.toast("Sample factory loaded");
      view.reload();
    },
    create: () => openForm({
      title: "New work order", submit: "Create",
      fields: [
        { name: "item_id", label: "Item to make", type: "select", required: true, options: [...makeable] },
        { name: "qty", label: "Quantity", type: "number", required: true },
        { name: "planned_start", label: "Start", type: "date", value: today },
        { name: "due_date", label: "Due", type: "date", value: today },
        { name: "priority", label: "Priority (1 is most urgent)", type: "number", value: 5 },
        { name: "batch_no", label: "Batch number" },
      ],
      onSubmit: async (d) => view.go(orderScreen, (await view.post("/work-orders", d)).id),
    }),
  };
}

async function orderScreen(view, id) {
  const [o, cost] = await Promise.all([view.get(`/work-orders/${id}`), view.get(`/work-orders/${id}/cost`)]);
  const live = ["released", "in_progress"].includes(o.status);
  const short = o.materials.filter((m) => m.shortage > 0);
  const waiting = o.materials.filter((m) => m.issue_method === "manual" && m.qty_required > m.qty_issued);
  view.show(html`
    <div class="card">
      <div class="row between wrap gap-12 mb-12"><div><h3>${o.wo_no} · ${o.item_name}</h3>
        <div class="muted small">${qty(o.qty_received)} of ${qty(o.qty_planned)} ${o.uom} received${o.qty_rejected ? html`, ${qty(o.qty_rejected)} rejected` : ""} · due ${o.due_date} · priority ${o.priority}</div></div>${badge(o.status)}</div>
      <div class="mfg-actions">
        ${button("← All orders", "back")}
        ${o.status === "draft" && button("Release to shop floor", "release", {}, "primary")}
        ${(live || (o.status === "completed" && waiting.length > 0)) && button("Issue materials", "issue", {}, "primary")}
        ${live && button("Receive finished goods", "receive", {}, "ok")}
        ${live && button("Complete", "complete")}
        ${o.status === "completed" && button("Close and post variance", "close", {}, "primary")}
        ${(live || o.status === "draft") && button("Cancel order", "cancel")}
      </div>
      ${o.status === "draft" && short.length > 0 && html`<div class="error-box mt-12">Short of ${short.map((m) => `${m.sku} (${qty(m.shortage)} ${m.uom})`).join(", ")}</div>`}
    </div>
    <div class="card"><h3>Operations</h3>${table([
      ["Step", (j) => j.seq], ["Operation", (j) => html`${j.name}${j.is_subcontract ? html` <span class="muted small">outside</span>` : ""}`],
      ["Good", (j) => qty(j.qty_good), "num"], ["Rejected", (j) => qty(j.qty_rejected), "num"],
      ["Minutes: actual / standard", (j) => `${qty(j.actual_minutes)} / ${qty(j.std_minutes)}`, "num"],
      ["Quality", (j) => j.qc_status === "not_required" ? "" : html`${badge(j.qc_status)} ${live && j.qc_status !== "passed" && j.qty_good > 0 ? html`${button("Pass", "qc", { id: j.id, result: "passed" })} ${button("Fail", "qc", { id: j.id, result: "failed" })}` : ""}`],
      ["Status", (j) => badge(j.status)],
    ], o.job_cards, o.status === "draft" ? "Job cards appear when the order is released." : "This order has no operations.")}</div>
    <div class="card"><h3>Materials</h3>${table([
      ["Item", itemCell], ["Needed", (m) => html`${qty(m.qty_required)} ${m.uom}`, "num"], ["Issued", (m) => qty(m.qty_issued), "num"], ["In stock", (m) => qty(m.on_hand), "num"],
      ["How", (m) => (m.issue_method === "backflush" ? "Automatic on receipt" : "Issued by hand")],
      ["", (m) => (live || o.status === "completed") && m.qty_issued > 0 ? button("Return", "return", { id: m.id }) : ""],
    ], o.materials)}</div>
    ${o.outputs.length > 0 && html`<div class="card"><h3>Other outputs</h3>${table([
      ["Item", itemCell], ["Type", (x) => words(x.output_type)], ["Planned", (x) => qty(x.qty_planned), "num"], ["Received", (x) => qty(x.qty_received), "num"], ["Value each", (x) => money(x.unit_value), "num"],
    ], o.outputs)}</div>`}
    ${o.status !== "draft" && html`<div class="grid-2">
      <div class="card"><h3>Standard against actual cost</h3>
        ${table([["Cost", (b) => words(b.bucket)], ["Standard", (b) => money(b.standard), "num"], ["Actual", (b) => money(b.actual), "num"], ["Difference", (b) => money(b.variance), "num"]],
          cost.buckets.filter((b) => b.standard || b.actual), "Costs appear as work is booked.")}
        <p class="small mt-12">Standard cost each: <b>${money(cost.standard_unit_cost)}</b>${cost.actual_unit_cost !== null && ["completed", "closed"].includes(o.status) && html` · actual: <b>${money(cost.actual_unit_cost)}</b>`}</p>
        <p class="muted small">Standard is for the good units received so far. ${o.status === "closed" ? html`Variance posted: ${money(cost.variance_posted)}.` : html`Still in progress: ${money(cost.wip_value)}.`}</p></div>
      <div class="card"><h3>Stock movements</h3>${table([
        ["Item", itemCell], ["Type", (t) => words(t.txn_type)], ["Qty", (t) => qty(t.qty), "num"], ["Value", (t) => money(t.value), "num"]], o.stock_txns, "None yet.")}</div></div>`}`);

  const act = (path, body) => view.post(`/work-orders/${id}/${path}`, body).then(view.reload);
  view.actions = {
    back: () => view.go(ordersTab),
    release: () => (short.length ? openForm({
      title: "Release with a shortage?", submit: "Release anyway", fields: [],
      note: `Not enough of ${short.map((m) => m.sku).join(", ")}. What is available is reserved, and the rest can be issued once it arrives.`,
      onSubmit: () => act("release", { allow_shortage: true }),
    }) : act("release")),
    complete: () => act("complete"),
    close: () => act("close"),
    cancel: () => openForm({ title: `Cancel ${o.wo_no}?`, note: "Reserved stock is freed. A cancelled order cannot be reopened.", submit: "Cancel order", fields: [], onSubmit: () => act("cancel") }),
    qc: ({ id: card, result }) => view.post(`/job-cards/${card}/qc`, { result }).then(view.reload),
    issue: () => {
      if (!waiting.length) throw new Error("Everything issued by hand is already out");
      const ids = waiting.map((m) => [m.id, `${m.sku} · ${m.item_name}`]);
      openForm({
        title: "Issue materials", submit: "Issue",
        fields: [
          { name: "lines", label: "Materials", initial: waiting.map((m) => ({ material_id: m.id, qty: +(m.qty_required - m.qty_issued).toFixed(4) })), rows: [
            { name: "material_id", label: "Item", type: "select", required: true, options: ids },
            { name: "qty", label: "Quantity", type: "number", required: true },
            { name: "batch_no", label: "Batch" }, { name: "serial_nos", label: "Serials, comma-separated" }] },
          { name: "allow_excess", label: "Allow excess over the BOM", type: "checkbox" },
        ],
        onSubmit: (d) => {
          if (!d.lines.length) throw new Error("Add at least one line");
          return act("issue", { ...d, lines: d.lines.map(splitSerials) });
        },
      });
    },
    return: ({ id: material_id }) => openForm({
      title: "Return material to stock", submit: "Return",
      fields: [{ name: "qty", label: "Quantity", type: "number", required: true }, { name: "batch_no", label: "Batch" }, { name: "serial_nos", label: "Serials, comma-separated" }],
      onSubmit: (d) => act("return", splitSerials({ ...d, material_id })),
    }),
    receive: () => {
      const last = o.job_cards[o.job_cards.length - 1];
      openForm({
        title: "Receive finished goods", submit: "Receive",
        note: last ? "Units must have finished the last operation. Backflushed materials and by-products are booked with them." : "Backflushed materials and by-products are booked with them.",
        fields: [
          { name: "qty_good", label: "Good units", type: "number", value: last ? Math.max(0, +(last.qty_good - o.qty_received).toFixed(4)) : +(o.qty_planned - o.qty_received - o.qty_rejected).toFixed(4) },
          ...(last ? [] : [{ name: "qty_rejected", label: "Rejected units", type: "number" }, { name: "reject_reason", label: "Reason for rejects" }]),
          { name: "batch_no", label: "Batch number", value: o.batch_no }, { name: "expiry_date", label: "Expiry", type: "date" },
          { name: "serial_nos", label: "Serials, comma-separated" },
          ...(waiting.length ? [{ name: "allow_unissued", label: "Receive even if materials were not issued", type: "checkbox" }] : []),
        ],
        onSubmit: (d) => act("receive", splitSerials(d)),
      });
    },
  };
}

const splitSerials = (d) => (d.serial_nos ? { ...d, serial_nos: d.serial_nos.split(",").map((s) => s.trim()).filter(Boolean) } : d);

// ── BOMs ────────────────────────────────────────────────────────────────
async function bomsTab(view) {
  const { boms } = await view.get("/boms");
  view.show(html`<div class="card"><div class="row between mb-12"><h3>Bills of material and recipes</h3>${button("New BOM", "create", {}, "primary")}</div>
    ${table([
      ["BOM", (b) => button(`${b.bom_no} v${b.version}`, "view", { id: b.id })], ["Item", itemCell],
      ["Type", (b) => (b.is_phantom ? "phantom" : b.bom_type)], ["Makes", (b) => html`${qty(b.base_qty)} ${b.uom}`, "num"],
      ["From", (b) => b.effective_from || ""], ["Status", (b) => badge(b.status)],
    ], boms, "No BOMs yet.")}</div>`);
  view.actions = { view: ({ id }) => view.go(bomScreen, id), create: () => bomForm(view) };
}

async function bomForm(view, bom) {
  const [items, { routings }] = await Promise.all([itemOptions(view), view.get("/routings")]);
  openForm({
    title: bom ? `Edit ${bom.bom_no} v${bom.version}` : "New BOM", submit: "Save draft",
    note: "For a recipe, enter percentages instead of quantities. They must add up to 100.",
    values: bom && { ...bom, lines: bom.lines.map((l) => ({ ...l, qty: l.formula_pct ? "" : l.entered_qty, uom: l.entered_uom })) },
    fields: [
      ...(bom ? [] : [{ name: "item_id", label: "Item it makes", type: "select", required: true, options: items }]),
      { name: "base_qty", label: "Quantity it makes", type: "number", value: 1, required: true },
      { name: "bom_type", label: "Type", type: "select", required: true, value: "discrete", options: [["discrete", "Bill of material"], ["recipe", "Recipe or formula"]] },
      { name: "routing_id", label: "Routing", type: "select", options: routings.map((r) => [r.id, r.name]) },
      { name: "is_phantom", label: "Phantom: built inside its parent", type: "checkbox" },
      { name: "lines", label: "Components", rows: [
        { name: "item_id", label: "Item", type: "select", required: true, options: items },
        { name: "qty", label: "Quantity", type: "number" }, { name: "formula_pct", label: "or recipe %", type: "number" },
        { name: "uom", label: "Unit", placeholder: "stock unit" }, { name: "scrap_pct", label: "Scrap %", type: "number" },
        { name: "operation_seq", label: "Used at step", type: "number" },
        { name: "issue_method", label: "Issue", type: "select", required: true, value: "manual", options: [["manual", "By hand"], ["backflush", "Automatic"]] }] },
      { name: "outputs", label: "Co-products, by-products and scrap", initial: [], rows: [
        { name: "item_id", label: "Item", type: "select", required: true, options: items },
        { name: "output_type", label: "Type", type: "select", required: true, options: [["co_product", "Co-product"], ["by_product", "By-product"], ["scrap", "Scrap"]] },
        { name: "qty", label: "Quantity", type: "number", required: true }, { name: "cost_share_pct", label: "Cost share % (co-product)", type: "number" },
        { name: "unit_value", label: "Value each (others)", type: "number" }] },
    ],
    onSubmit: async (d) => view.go(bomScreen, (bom ? await view.put(`/boms/${bom.id}`, { ...d, routing_id: d.routing_id || null }) : await view.post("/boms", d)).id),
  });
}

async function bomScreen(view, id) {
  const [b, tree, cost] = await Promise.all([view.get(`/boms/${id}`), view.get(`/boms/${id}/explode?qty=1`), view.get(`/boms/${id}/cost`)]);
  const branch = (nodes) => html`<ul class="mfg-tree">${nodes.map((n) => html`<li>${itemCell(n)} · <b>${qty(n.qty)}</b> ${n.uom}
    ${n.is_phantom && html`<span class="badge badge-info">phantom</span>`}${n.children.length > 0 && branch(n.children)}</li>`)}</ul>`;
  view.show(html`
    <div class="card"><div class="row between mb-12"><div><h3>${b.bom_no} v${b.version} · ${b.item_name}</h3>
      <div class="muted small">Makes ${qty(b.base_qty)} ${b.uom}${b.effective_from && html` · in force from ${b.effective_from}`}${b.effective_to && html` until ${b.effective_to}`}</div></div>${badge(b.status)}</div>
      <div class="mfg-actions">${button("← All BOMs", "back")}
        ${b.status === "draft" && button("Edit", "edit")}
        ${b.status === "draft" && b.version === 1 && button("Activate", "activate", {}, "primary")}
        ${b.status === "active" && button("Raise a change note", "change", {}, "primary")}</div></div>
    <div class="grid-2">
      <div class="card"><h3>What goes into one ${b.uom}</h3>${branch(tree.children)}</div>
      <div class="card"><h3>Standard cost of ${qty(cost.qty)} ${b.uom}</h3>
        ${table([["Cost", (r) => r[0]], ["Amount", (r) => money(r[1]), "num"]],
          [["Material", cost.material], ["Labour", cost.labour], ["Machine", cost.machine], ["Overhead", cost.overhead], ["Outside work", cost.subcontract], ["Less by-products and scrap", -cost.recovery]].filter((r) => r[1]))}
        <p class="mt-12">Cost each: <b>${money(cost.unit_cost)}</b></p></div></div>
    ${b.outputs.length > 0 && html`<div class="card"><h3>Other outputs</h3>${table([
      ["Item", itemCell], ["Type", (o) => words(o.output_type)], ["Quantity", (o) => html`${qty(o.qty)} ${o.uom}`, "num"], ["Cost share", (o) => (o.cost_share_pct ? `${qty(o.cost_share_pct)}%` : ""), "num"], ["Value each", (o) => (o.unit_value ? money(o.unit_value) : ""), "num"]], b.outputs)}</div>`}`);
  view.actions = {
    back: () => view.go(bomsTab), edit: () => bomForm(view, b),
    activate: () => view.post(`/boms/${id}/activate`).then(view.reload),
    change: () => openForm({
      title: "Raise an engineering change note", submit: "Create draft version", note: "This copies the BOM into a new version to edit. The current one stays in force until the change is approved and implemented.",
      fields: [{ name: "title", label: "What is changing", required: true }, { name: "reason", label: "Why" }],
      onSubmit: async (d) => view.go(changeScreen, (await view.post("/ecns", { ...d, bom_id: id })).id),
    }),
  };
}

// ── Engineering change notes ────────────────────────────────────────────
async function changesTab(view) {
  const { ecns } = await view.get("/ecns");
  view.show(html`<div class="card"><h3>Engineering change notes</h3>${table([
    ["Note", (e) => button(e.ecn_no, "view", { id: e.id })], ["Change", (e) => e.title], ["Item", itemCell], ["Takes effect", (e) => e.effective_date || ""], ["Status", (e) => badge(e.status)],
  ], ecns, "No change notes. Open an active BOM to raise one.")}</div>`);
  view.actions = { view: ({ id }) => view.go(changeScreen, id) };
}

async function changeScreen(view, id) {
  const e = await view.get(`/ecns/${id}`);
  view.show(html`<div class="card"><div class="row between mb-12"><div><h3>${e.ecn_no} · ${e.title}</h3>
      <div class="muted small">${e.item_name}: version ${e.from_version} to ${e.to_version}${e.reason && html` · ${e.reason}`}</div></div>${badge(e.status)}</div>
    <div class="mfg-actions mb-12">${button("← All change notes", "back")} ${button("Open new version", "bom")}
      ${e.status === "draft" && button("Submit for approval", "submit", {}, "primary")}
      ${e.status === "submitted" && html`${button("Approve", "decide", { decision: "approved" }, "ok")} ${button("Reject", "decide", { decision: "rejected" })}`}
      ${e.status === "approved" && button("Implement", "implement", {}, "primary")}</div>
    ${e.status === "submitted" && html`<p class="muted small mb-12">Someone other than the person who submitted it has to approve.</p>`}
    ${table([["Component", (c) => c.sku], ["Was, per unit", (c) => qty(c.old_qty), "num"], ["Now, per unit", (c) => qty(c.new_qty), "num"]], e.changes, "No quantities have changed yet. Open the new version to edit it.")}</div>`);
  const act = (path, body) => view.post(`/ecns/${id}/${path}`, body).then(view.reload);
  view.actions = {
    back: () => view.go(changesTab), bom: () => view.go(bomScreen, e.to_bom_id), submit: () => act("submit"), decide: (d) => act("decide", d),
    implement: () => openForm({
      title: "Implement the change", submit: "Implement", note: "Orders already released keep the old version.",
      fields: [{ name: "effective_date", label: "Takes effect on", type: "date", value: new Date().toLocaleDateString("en-CA") }], onSubmit: (d) => act("implement", d),
    }),
  };
}

// ── Work centers and routings ───────────────────────────────────────────
async function resourcesTab(view) {
  const [{ work_centers: centers }, { shifts }, { routings }] = await Promise.all([view.get("/work-centers"), view.get("/shifts"), view.get("/routings")]);
  const nameOf = Object.fromEntries(centers.map((c) => [c.id, c.name]));
  view.show(html`
    <div class="card"><div class="row between wrap gap-8 mb-12"><h3>Work centers</h3><div class="mfg-actions">${centers.length > 0 && button("Add machine", "machine")}${button("Add work center", "center", {}, "primary")}</div></div>
      ${table([["Code", (c) => c.code], ["Name", (c) => c.name], ["Machines", (c) => (c.machines.length ? c.machines.map((m) => html`${m.name} ${badge(m.status)} `) : `${c.stations} station(s)`)],
        ["Shifts", (c) => c.shifts.map((s) => s.name).join(", ") || "none"], ["Cost per hour", (c) => money(c.labour_rate + c.machine_rate + c.overhead_rate), "num"]], centers)}</div>
    <div class="grid-2">
      <div class="card"><div class="row between mb-12"><h3>Shifts</h3>${button("Add shift", "shift")}</div>
        ${table([["Name", (s) => s.name], ["Hours", (s) => `${s.start_time} to ${s.end_time}`], ["Working minutes", (s) => qty(s.net_minutes), "num"]], shifts)}</div>
      <div class="card"><div class="row between mb-12"><h3>Routings</h3>${button("Add routing", "routing")}</div>
        ${table([["Name", (r) => r.name], ["Steps", (r) => r.operations.map((o) => `${o.seq} ${o.name} (${o.is_subcontract ? "outside" : nameOf[o.work_center_id]})`).join(" → ")]], routings)}</div></div>`);
  const save = (path) => (d) => view.post(path, d).then(view.reload);
  view.actions = {
    center: () => openForm({
      title: "Add work center", fields: [
        { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true },
        { name: "center_type", label: "Type", type: "select", required: true, value: "machine", options: [["machine", "Machine"], ["labour", "Labour"], ["assembly", "Assembly"]] },
        { name: "labour_rate", label: "Labour ₹ per hour", type: "number" }, { name: "machine_rate", label: "Machine ₹ per hour", type: "number" }, { name: "overhead_rate", label: "Overhead ₹ per hour", type: "number" },
        { name: "stations", label: "Stations, if no machines are listed", type: "number", value: 1 }, { name: "efficiency_pct", label: "Efficiency %", type: "number", value: 100 },
        { name: "shift", label: "Shift", type: "select", options: shifts.map((s) => [s.id, s.name]) }],
      onSubmit: ({ shift, ...d }) => save("/work-centers")({ ...d, shift_ids: shift ? [shift] : [] }),
    }),
    machine: () => openForm({ title: "Add machine", fields: [
      { name: "work_center_id", label: "Work center", type: "select", required: true, options: centers.map((c) => [c.id, c.name]) }, { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true }], onSubmit: save("/machines") }),
    shift: () => openForm({ title: "Add shift", note: "Working days are numbers from 1 (Monday) to 7 (Sunday).", fields: [
      { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true }, { name: "start_time", label: "Starts", type: "time", required: true }, { name: "end_time", label: "Ends", type: "time", required: true },
      { name: "break_minutes", label: "Break minutes", type: "number", value: 30 }, { name: "working_days", label: "Working days", value: "1,2,3,4,5,6" }], onSubmit: save("/shifts") }),
    routing: () => openForm({ title: "Add routing", fields: [
      { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true },
      { name: "operations", label: "Operations, in order", rows: [
        { name: "name", label: "Operation", required: true }, { name: "work_center_id", label: "Work center", type: "select", options: centers.map((c) => [c.id, c.name]), blank: "Outside" },
        { name: "setup_minutes", label: "Setup minutes", type: "number" }, { name: "run_minutes", label: "Minutes per unit", type: "number" }, { name: "subcontract_rate", label: "Outside ₹ per unit", type: "number" },
        { name: "instructions", label: "Instructions" }, { name: "qc_required", label: "Quality check", type: "checkbox" }] }],
    onSubmit: (d) => save("/routings")({ ...d, operations: d.operations.map((o) => ({ ...o, is_subcontract: !o.work_center_id })) }) }),
  };
}

// ── Reports ─────────────────────────────────────────────────────────────
async function reportsTab(view) {
  const [wip, { work_centers: rows }, { downtime }] = await Promise.all([view.get("/reports/wip"), view.get("/reports/efficiency"), view.get("/downtime")]);
  const pct = (v) => (v === null ? "–" : `${v}%`);
  const names = Object.fromEntries(rows.map((r) => [r.work_center_id, r.name]));
  view.show(html`
    <div class="card"><div class="row between mb-12"><h3>Work in progress: ${money(wip.total)}</h3>
      <span class="badge badge-${wip.matches_ledger ? "ok" : "danger"}">${wip.matches_ledger ? "matches the ledger" : `ledger says ${money(wip.ledger_balance)}`}</span></div>
      ${table([["Order", (o) => o.wo_no], ["Item", itemCell], ["Material", (o) => money(o.act_material), "num"], ["Labour, machine, overhead", (o) => money(o.act_labour + o.act_machine + o.act_overhead), "num"],
        ["Outside work", (o) => money(o.act_subcontract), "num"], ["Received", (o) => money(o.value_received), "num"], ["Still in progress", (o) => money(o.wip_value), "num"]], wip.orders, "Nothing in progress.")}</div>
    <div class="card"><h3>Equipment effectiveness, last 30 days</h3>${table([["Work center", (r) => r.name], ["Minutes run", (r) => qty(r.run_minutes), "num"], ["Availability", (r) => pct(r.availability_pct), "num"],
      ["Performance", (r) => pct(r.performance_pct), "num"], ["Quality", (r) => pct(r.quality_pct), "num"], ["OEE", (r) => pct(r.oee_pct), "num"]], rows)}</div>
    <div class="card"><h3>Stoppages</h3>${table([["Work center", (d) => names[d.work_center_id]], ["Reason", (d) => d.reason], ["Kind", (d) => d.category], ["Started", (d) => new Date(d.started_at).toLocaleString()],
      ["Minutes", (d) => (d.ended_at ? qty(d.minutes) : "still stopped"), "num"]], downtime, "No stoppages recorded.")}</div>`);
}
