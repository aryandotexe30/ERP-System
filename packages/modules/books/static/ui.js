import { screens } from "/js/ui.js";
import { balanceSheetTab, cashFlowTab, dayBookTab, trialBalanceTab } from "./accounts.js";
import { bankTab } from "./bank.js";
import { gstr1Tab, gstr3bTab } from "./gst.js";

export const render = screens({
  base: "/api/v1/books",
  tabs: [["balance", "Balance sheet", balanceSheetTab], ["cash", "Cash flow", cashFlowTab], ["trial", "Trial balance", trialBalanceTab], ["day", "Day book", dayBookTab], ["bank", "Bank", bankTab], ["gstr1", "GSTR-1", gstr1Tab], ["gstr3b", "GSTR-3B", gstr3bTab]],
});
