import { screens } from "/js/ui.js";
import { can } from "/js/api.js";
import { archiveTab, libraryTab, renewalsTab } from "./documents.js";
import { conversationsTab, noticesTab, preferencesTab, wordingTab } from "./inbox.js";
import { mailTab } from "./mail.js";
import { loginsTab, pricesTab, settingsTab, waitingTab } from "./portals.js";

const TABS = {
  inbox: () => [["notices", "Notices", noticesTab], ["notes", "Conversations", conversationsTab], ["mine", "My settings", preferencesTab], ...(can("dms.admin") ? [["email", "Email account", mailTab], ["wording", "Wording and channels", wordingTab]] : [])],
  documents: () => [["all", "Library", libraryTab], ["renewals", "Renewals", renewalsTab], ["archive", "Archived", archiveTab]],
  portals: () => [["waiting", "What came in", waitingTab], ["prices", "Price requests", pricesTab], ["logins", "Logins", loginsTab], ...(can("dms.admin") ? [["settings", "Settings", settingsTab]] : [])],
};

export const render = (container, ctx) => screens({ base: "/api/v1/dms", tabs: TABS[ctx.module.id]() })(container, ctx);
