import { can } from "/js/api.js";
import { screens } from "/js/ui.js";
import { buyingTab, lateTab, qualityTab } from "./advice.js";
import { askTab } from "./assistant.js";
import { researchTab } from "./research.js";
import { settingsTab } from "./settings.js";

const tabs = () => [
  can("procurement.read") && ["buying", "What to buy", buyingTab],
  can("finance.ar.read") && ["late", "Late payments", lateTab],
  can("qms.read") && ["quality", "Quality", qualityTab],
  ["ask", "Ask", askTab],
  ["research", "Market research", researchTab],
  can("core.admin") && ["settings", "Settings", settingsTab],
].filter(Boolean);

export const render = (container, ctx) => screens({ base: "/api/v1/assistant", tabs: tabs() })(container, ctx);
