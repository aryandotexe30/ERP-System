import { can } from "/js/api.js";
import { badge, html } from "/js/ui.js";

export const writes = () => can("sales.write");

const STATES = {
  reading: ["in_progress", "Being read"], unread: ["pending", "Needs typing in"], review: ["pending", "Needs you"], done: ["completed", "Set up"], rejected: ["cancelled", "Turned down"], undone: ["archived", "Undone"],
};
const STAGES = { "Waiting for approval to buy": "pending", "Needs a supplier": "pending", "Waiting for materials": "in_progress", "Being made": "in_progress", "Ready to send": "ready", Sent: "delivered", Cancelled: "cancelled" };

export const state = (order) => {
  const stage = order.stage || order.track?.stage;
  return order.status === "done" && stage ? badge(STAGES[stage] || "ready", stage) : badge(...STATES[order.status]);
};

/** How certain a match is, in a word and a figure. */
export const sure = (score) => badge(score >= 95 ? "approved" : score >= 70 ? "pending" : "rejected", `${score}% sure`);

/** Minutes as hours, to the nearest quarter. */
export const hours = (minutes) => `${(Math.round(minutes / 15) / 4).toLocaleString("en-IN")} h`;
export const shortDay = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });

export const list = (items) => html`<ul class="todo">${items}</ul>`;
