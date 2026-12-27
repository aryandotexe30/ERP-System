import { can } from "/js/api.js";
import { screens } from "/js/ui.js";
import { articlesTab } from "./articles.js";
import { contractsTab } from "./contracts.js";
import { equipmentTab } from "./equipment.js";
import { jobsTab, myJobsTab } from "./jobs.js";
import { plansTab } from "./plans.js";
import { reportsTab } from "./reports.js";
import { settingsTab } from "./settings.js";
import { ticketsTab } from "./tickets.js";
import { todayTab } from "./today.js";

/** The tabs a person needs. A technician gets only what is of use on a visit. */
function tabs() {
  const manages = can("cmms.write");
  const fieldOnly = can("cmms.work") && !manages && !can("cmms.ticket");
  if (fieldOnly) return [["my-jobs", "My jobs", myJobsTab], ["jobs", "All jobs", jobsTab], ["equipment", "Equipment", equipmentTab], ["articles", "Help articles", articlesTab]];
  return [
    ["today", "Today", todayTab],
    ["tickets", "Tickets", ticketsTab],
    ["jobs", "Jobs", jobsTab],
    can("cmms.work") && ["my-jobs", "My jobs", myJobsTab],
    ["equipment", "Equipment", equipmentTab],
    ["contracts", "Contracts", contractsTab],
    ["plans", "Maintenance", plansTab],
    ["articles", "Help articles", articlesTab],
    ["reports", "Reports", reportsTab],
    manages && ["settings", "Setup", settingsTab],
  ].filter(Boolean);
}

export const render = (container, ctx) => screens({ base: "/api/v1/support", tabs: tabs() })(container, ctx);
