import { can } from "/js/api.js";
import { screens } from "/js/ui.js";
import { addStyles, approves, plans } from "./shared.js";
import { projectsTab } from "./projects.js";
import { approvalsTab, myWeekTab } from "./hours.js";
import { teamTab } from "./team.js";
import { templatesTab } from "./templates.js";

export function render(container, ctx) {
  addStyles();
  const tabs = [
    ["projects", "Projects", projectsTab],
    can("projects.time") && ["hours", "My hours", myWeekTab],
    approves() && ["approvals", "Approve hours", approvalsTab],
    ["team", "Team", teamTab],
    plans() && ["templates", "Templates", templatesTab],
  ].filter(Boolean);
  return screens({ base: "/api/v1/projects", tabs })(container, ctx);
}
