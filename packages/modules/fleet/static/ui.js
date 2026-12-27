import { screens } from "/js/ui.js";
import { driverPage } from "./driver.js";
import { expensesTab, fuelTab } from "./money.js";
import { overviewTab } from "./overview.js";
import { driversTab, papersTab, vehiclesTab } from "./registry.js";
import { reportsTab } from "./reports.js";
import { tripsTab } from "./trips.js";
import { upkeepTab } from "./upkeep.js";

const BASE = "/api/v1/fleet";
const main = screens({ base: BASE, tabs: [
  ["today", "Today", overviewTab],
  ["trips", "Trips", tripsTab],
  ["vehicles", "Vehicles", vehiclesTab],
  ["drivers", "Drivers", driversTab],
  ["fuel", "Fuel", fuelTab],
  ["costs", "Costs", expensesTab],
  ["workshop", "Workshop", upkeepTab],
  ["papers", "Papers", papersTab],
  ["reports", "Reports", reportsTab],
] });
const driver = screens({ base: BASE, screen: driverPage });

export const render = (container, ctx) => (ctx.module?.id === "fleet_driver" ? driver : main)(container, ctx);
