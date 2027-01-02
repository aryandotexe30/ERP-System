import { screens } from "./kit.js";
import { inspectionsTab } from "./inspections.js";
import { ncrsTab } from "./ncrs.js";
import { capasTab } from "./capas.js";
import { complaintsTab } from "./complaints.js";
import { certificatesTab } from "./certificates.js";
import { equipmentTab } from "./equipment.js";
import { templatesTab } from "./templates.js";
import { reportsTab } from "./reports.js";

const BASE = "/api/v1/qms";
const TABS = [
  ["inspections", "Inspections", inspectionsTab],
  ["ncrs", "Non-conformances", ncrsTab],
  ["capas", "Corrective actions", capasTab],
  ["complaints", "Complaints", complaintsTab],
  ["certificates", "Certificates & batches", certificatesTab],
  ["equipment", "Calibration", equipmentTab],
  ["templates", "Templates", templatesTab],
  ["reports", "Supplier quality", reportsTab],
];

export const render = screens({ tabs: TABS, base: BASE });
