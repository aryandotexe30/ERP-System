import { screens } from "/js/ui.js";
import { findTab } from "./find.js";
import { leadsTab, todoTab } from "./leads.js";
import { resultsScreen } from "./results.js";

const BASE = "/api/v1/leads";
const main = screens({ base: BASE, tabs: [["todo", "To do", todoTab], ["leads", "All leads", leadsTab], ["find", "Find leads", findTab]] });
const results = screens({ base: BASE, screen: resultsScreen });
export const render = (container, ctx) => (ctx.module?.id === "lead_results" ? results : main)(container, ctx);
