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

export const list = (items) => html`<ul class="todo">${items}</ul>`;
