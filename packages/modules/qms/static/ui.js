import { screens } from "./kit.js";
import { inspectionsTab } from "./inspections.js";
import { ncrsTab } from "./ncrs.js";
import { templatesTab } from "./templates.js";
import { reportsTab } from "./reports.js";

const BASE = "/api/v1/qms";
const TABS = [
  ["inspections", "Inspections", inspectionsTab],
  ["ncrs", "Non-conformances", ncrsTab],
  ["templates", "Templates", templatesTab],
  ["reports", "Supplier quality", reportsTab],
];

export const render = screens({ tabs: TABS, base: BASE });
