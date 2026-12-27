import { can } from "/js/api.js";
import { screens } from "/js/ui.js";
import { researchTab } from "./research.js";
import { settingsTab } from "./settings.js";

const tabs = () => [["research", "Market research", researchTab], ...(can("core.admin") ? [["settings", "Settings", settingsTab]] : [])];

export const render = (container, ctx) => screens({ base: "/api/v1/assistant", tabs: tabs() })(container, ctx);
