// The number of unread notices, shown on the Inbox in the menu.
import { api } from "/js/api.js";

export async function countUnread(known) {
  const unread = typeof known === "number" ? known : await api("/api/v1/dms/inbox/count").then((r) => r.unread).catch(() => 0);
  document.querySelectorAll('[data-route="#/module/inbox"]').forEach((el) => {
    let dot = el.querySelector(".unread-count");
    if (!dot) { dot = document.createElement("span"); dot.className = "unread-count"; el.append(dot); }
    dot.textContent = unread > 99 ? "99+" : unread;
    dot.setAttribute("aria-label", `${unread} unread`);
    dot.hidden = !unread;
  });
}

let timer;
export function startBell() {
  clearInterval(timer);
  countUnread();
  timer = setInterval(() => { if (!document.hidden) countUnread(); }, 60000);
}
