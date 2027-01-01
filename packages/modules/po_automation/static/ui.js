import { screens } from "/js/ui.js";
import { incomingTab } from "./incoming.js";
import { catalogueTab } from "./catalogue.js";
import { peopleTab } from "./people.js";
import { limitsTab } from "./limits.js";
import { teamsTab } from "./messages.js";

export const render = screens({
  base: "/api/v1/po-automation",
  tabs: [["incoming", "Orders", incomingTab], ["catalogue", "Catalogue", catalogueTab], ["people", "People", peopleTab], ["teams", "Who is told", teamsTab], ["limits", "What runs by itself", limitsTab]],
});
