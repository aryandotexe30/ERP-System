// Businesses around your factory, from OpenStreetMap.
import { button, card, date, html, openForm, table } from "/js/ui.js";
import { plural, write } from "./kit.js";

const SIZE = 300, MIDDLE = SIZE / 2, REACH = MIDDLE - 16;

/** Dots around your factory, north on top. Only distances and directions, no map behind it. */
function radar(found, { lat, lon, km }) {
  const dot = (b) => {
    const east = (b.lon - lon) * 111.32 * Math.cos((lat * Math.PI) / 180), north = (b.lat - lat) * 111.32;
    return html`<circle cx="${(MIDDLE + (east / km) * REACH).toFixed(1)}" cy="${(MIDDLE - (north / km) * REACH).toFixed(1)}" r="4" fill="var(--accent)" fill-opacity=".65"><title>${b.name}, ${b.km} km</title></circle>`;
  };
  return html`<svg viewBox="0 0 ${SIZE} ${SIZE}" role="img" aria-label="${plural(found.length, "business", "businesses")} around you, up to ${km} km away" style="display:block;width:100%;max-width:300px;margin:0 auto 12px">
    ${[1, 2 / 3, 1 / 3].map((part) => html`<circle cx="${MIDDLE}" cy="${MIDDLE}" r="${(REACH * part).toFixed(1)}" fill="none" stroke="var(--border)"/><text x="${MIDDLE}" y="${(MIDDLE - REACH * part - 3).toFixed(1)}" text-anchor="middle" font-size="10" fill="var(--muted)">${Math.round(km * part)} km</text>`)}
    ${found.map(dot)}<circle cx="${MIDDLE}" cy="${MIDDLE}" r="6" fill="var(--marigold)"><title>You</title></circle></svg>`;
}

const contact = (b) => [b.phone, b.email].filter(Boolean).join(", ");

export function nearbyCard({ on, search, found }) {
  if (!on) return "";
  const r = search?.status === "done" && search.result;
  return card("Near your factory", html`
    ${search?.status === "running" && html`<div class="loading" aria-label="Looking"></div><p class="muted">Looking for ${search.question}. This can take a minute.</p>`}
    ${search?.status === "failed" && html`<div class="error-box" role="alert">${search.error}</div>`}
    ${!search && html`<p class="muted">Choose kinds of businesses and a distance. You get a list of real businesses on the map, tick the good ones and add them together. No AI needed.</p>`}
    ${r && html`<p class="muted small">${search.question}, ${date(search.created_at)}: ${plural(r.found, "business", "businesses")}${r.known > 0 && `, and ${r.known} you already have or left out`}.${r.found > r.kept && ` The nearest ${r.kept} are listed.`}${r.cut && " There were more than could be loaded, so some are missing. Choose a shorter distance or fewer kinds."} Measured in a straight line from ${r.place}.</p>
      ${found.length > 0 && radar(found, r)}`}
    ${(r || found.length > 0) && table([...(write() ? [["Pick", (b) => html`<input type="checkbox" data-near="${b.id}" aria-label="Pick ${b.name}">`]] : []), ["Business", (b) => html`<b>${b.name}</b><span class="sub">${b.city}</span>`], ["What the map says", (b) => html`${b.what}<span class="sub"><a href="${b.source_url}" target="_blank" rel="noopener noreferrer">On the map</a></span>`],
      ["Contact", (b) => html`${contact(b) || "–"}${b.website && html`<span class="sub">${b.website}</span>`}`], ["Away", (b) => `${b.km} km`, "num"]], found, { empty: "Nothing is waiting here. Try another kind or a longer distance. The map doesn't know every business.", search: found.length > 8 && "Find", export: found.length > 0 && "Businesses near you" })}
    ${write() && found.length > 0 && html`<p>${button("Add the picked ones as leads", "nearAdd", {}, "primary")} ${button("Don't show them again", "nearDrop")}</p>`}
    <p class="muted small">Data © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a>. Volunteers keep it, so check a business before you call.</p>`,
  { note: "Real businesses around you, from a free public map. You can add many at once", actions: write() && search?.status !== "running" && button("Look around", "nearby", {}, found.length ? "" : "primary") });
}

export function nearbyActions(view, { kinds, distances, home, search }, setup) {
  const decide = async (add) => {
    const ids = [...view.root.querySelectorAll("[data-near]:checked")].map((box) => box.dataset.near);
    if (!ids.length) return view.toast("Pick at least one business first");
    const { added, had } = await view.post("/nearby/decide", { ids, add });
    view.toast(add ? `${plural(added, "lead")} added${had ? `, ${had} you had already` : ""}` : `${ids.length} left out`);
    return view.reload();
  };
  return {
    nearAdd: () => decide(true),
    nearDrop: () => decide(false),
    nearby: (known) => {
      const last = search?.result || {};
      const chosen = known.kinds ? known.kinds.split(",") : last.kinds || [];
      openForm({
        title: "Businesses near you", submit: "Look", note: "Only the place, the distance and the kinds go to the map service. A new search replaces the ones you haven't decided on.",
        fields: [{ name: "where", label: "Where is your factory?", required: true, placeholder: "For example: Chakan, Pune", help: "Area and town" }, { name: "km", label: "How far?", type: "select", required: true, options: distances.map((d) => [String(d), `${d} km`]) },
          { name: "item_id", label: "What do you want to sell them?", type: "select", blank: "Not decided", options: setup.items, wide: true }, { heading: "Which kinds? One to six" }, ...kinds.map(([key, label]) => ({ name: key, label, type: "checkbox" }))],
        values: { where: last.where || known.where || home, km: String(last.km || 25), item_id: known.item_id || last.item_id, ...Object.fromEntries(chosen.map((k) => [k, true])) },
        onSubmit: (d) => view.post("/nearby", { where: d.where, km: d.km, item_id: d.item_id, kinds: kinds.map(([k]) => k).filter((k) => d[k]) }).then(view.reload),
      });
    },
  };
}
