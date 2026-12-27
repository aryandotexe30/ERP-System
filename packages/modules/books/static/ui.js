import { screens } from "/js/ui.js";
import { balanceSheetTab, cashFlowTab, dayBookTab, trialBalanceTab } from "./accounts.js";
import { assetsTab } from "./assets.js";
import { bankTab } from "./bank.js";
import { budgetsTab } from "./budgets.js";
import { closingTab, expensesTab } from "./closing.js";
import { gstr1Tab, gstr3bTab } from "./gst.js";
import { gstr2bTab } from "./gstr2b.js";
import { smallTab } from "./small.js";
import { tdsTab } from "./tax.js";

export const render = screens({
  base: "/api/v1/books",
  tabs: [["balance", "Balance sheet", balanceSheetTab], ["cash", "Cash flow", cashFlowTab], ["trial", "Trial balance", trialBalanceTab], ["day", "Day book", dayBookTab], ["bank", "Bank", bankTab], ["expenses", "Expenses", expensesTab], ["budgets", "Budgets", budgetsTab], ["assets", "Assets", assetsTab], ["gstr1", "GSTR-1", gstr1Tab], ["gstr2b", "GSTR-2B", gstr2bTab], ["gstr3b", "GSTR-3B", gstr3bTab], ["tds", "TDS", tdsTab], ["small", "Small suppliers", smallTab], ["closing", "Closing", closingTab]],
});
