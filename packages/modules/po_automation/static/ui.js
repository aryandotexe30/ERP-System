import { screens } from "/js/ui.js";
import { incomingTab } from "./incoming.js";
import { catalogueTab } from "./catalogue.js";
import { limitsTab } from "./limits.js";

export const render = screens({
  base: "/api/v1/po-automation",
  tabs: [["incoming", "Orders", incomingTab], ["catalogue", "Catalogue", catalogueTab], ["limits", "What runs by itself", limitsTab]],
});
