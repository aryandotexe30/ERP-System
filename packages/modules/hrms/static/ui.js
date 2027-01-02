import { can } from "/js/api.js";
import { screens } from "/js/ui.js";
import { fileTab, goalsTab, homeTab, payTab, requestsTab, teamTab } from "./me.js";
import { assetsTab } from "./file.js";
import { growthTab } from "./growth.js";
import { hiringTab } from "./hiring.js";
import { payrollTab } from "./payroll.js";
import { peopleTab } from "./people.js";
import { setupTab } from "./setup.js";
import { attendanceTab, leaveTab } from "./time.js";
import { todayTab } from "./today.js";

const BASE = "/api/v1/hrms";

const myHr = screens({ base: BASE, tabs: [["home", "Home", homeTab], ["requests", "Leave and claims", requestsTab], ["pay", "Payslips and tax", payTab], ["goals", "Goals", goalsTab], ["file", "Documents", fileTab], ["team", "My team", teamTab]] });

const office = () => screens({ base: BASE, tabs: [
  ["today", "Today", todayTab], ["people", "People", peopleTab], ["attendance", "Attendance", attendanceTab], ["leave", "Leave", leaveTab],
  ...(can("hrms.payroll.view") ? [["payroll", "Payroll", payrollTab]] : []), ["hiring", "Hiring", hiringTab], ["growth", "Reviews and training", growthTab], ["assets", "Assets", assetsTab], ["setup", "Setup", setupTab],
] });

/** The menu has two entries, HR & Payroll and My HR, and both load this file. */
export const render = (container, ctx) => (ctx.module.id === "my-hr" ? myHr : office())(container, ctx);
