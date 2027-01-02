import { can, screens } from "./kit.js";
import { gstTab } from "./gst.js";
import { importTab } from "./import.js";
import { profitTab } from "./profit.js";
import { registersTab } from "./registers.js";
import { accountsTab } from "./statements.js";

const TABS = [["statements", "Statements", accountsTab], ["gst", "GST", gstTab], ["profit", "Profit", profitTab], ["registers", "Registers", registersTab]];

export const render = (container, ctx) =>
  screens({ base: "/api/v1/reports", tabs: can("core.admin") ? [...TABS, ["import", "Bring in data", importTab]] : TABS })(container, ctx);
