from __future__ import annotations

import datetime as dt
import json
import os
import unittest
from decimal import Decimal
from typing import Any, Dict, Optional

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.hrms import formulas, statutory
from packages.modules.hrms.common import month_range, next_month

D = Decimal
PF_OLD, PF_NEW = (r[4] for r in statutory.DEFAULT_RULES if r[0] == "pf")
ESI, TDS = (next(r[4] for r in statutory.DEFAULT_RULES if r[0] == k) for k in ("esi", "tds"))


def rule(kind: str, state: str = "") -> Dict[str, Any]:
    return [r[4] for r in statutory.DEFAULT_RULES if r[0] == kind and r[1] == state][-1]


class RulesTest(unittest.TestCase):
    def test_wages_add_back_allowances_above_half(self) -> None:
        # The Labour Ministry's own example: 60,000 pay with 20,000 basic gives wages of 30,000.
        self.assertEqual(statutory.statutory_wage(D(20000), D(40000), {"excluded_cap_pct": 50}), 30000)
        self.assertEqual(statutory.statutory_wage(D(30000), D(20000), {"excluded_cap_pct": 50}), 30000)

    def test_provident_fund(self) -> None:
        at_cap = statutory.provident_fund([(PF_NEW, D(1))], D(25000), D(25000), 30)
        self.assertEqual((at_cap["employee"], at_cap["pension"], at_cap["employer_pf"]), (3000, 2083, 917))
        self.assertEqual(statutory.provident_fund([(PF_NEW, D(1))], D(35000), D(35000), 30)["employee"], 0)
        member = statutory.provident_fund([(PF_NEW, D(1))], D(35000), D(35000), 30, was_member=True)
        self.assertEqual((member["employee"], member["pension"], member["employer_pf"]), (3000, 0, 3000))
        older = statutory.provident_fund([(PF_NEW, D(1))], D(20000), D(20000), 60)
        self.assertEqual((older["pension"], older["employer_pf"]), (0, 2400))

    def test_provident_fund_when_the_ceiling_changes_mid_month(self) -> None:
        # September 2026, wages 20,000 on actual pay, not yet in the pension scheme (EPFO's illustration).
        pf = statutory.provident_fund([(PF_OLD, D(16) / 30), (PF_NEW, D(14) / 30)], D(20000), D(20000), 30, mode="member", on_actual=True)
        self.assertEqual((pf["employee"], pf["pension"], pf["employer_pf"]), (2400, 777, 1623))

    def test_state_insurance(self) -> None:
        got = statutory.state_insurance(ESI, D(15000), D(14990), D(31))
        self.assertEqual((got["employee"], got["employer"]), (113, 488))  # each share goes up to the next rupee
        self.assertEqual(statutory.state_insurance(ESI, D(22000), D(22000), D(31))["employer"], 0)
        self.assertGreater(statutory.state_insurance(ESI, D(22000), D(22000), D(31), covered_this_period=True)["employer"], 0)
        low = statutory.state_insurance(ESI, D(5000), D(5000), D(30))
        self.assertEqual((low["employee"], low["employer"]), (0, 163))

    def test_professional_tax(self) -> None:
        mh, wb, ka = rule("pt", "27"), rule("pt", "19"), rule("pt", "29")
        self.assertEqual([statutory.professional_tax(mh, D(g), 1) for g in (7500, 9000, 10001)], [0, 175, 200])
        self.assertEqual(statutory.professional_tax(mh, D(40000), 2), 300)
        self.assertEqual([statutory.professional_tax(mh, D(g), 1, woman=True) for g in (25000, 25001)], [0, 200])
        self.assertEqual([statutory.professional_tax(wb, D(g), 1) for g in (20000, 30000, 100001)], [0, 100, 208])
        self.assertEqual([statutory.professional_tax(ka, D(g), 1) for g in (24999, 25000)], [0, 200])

    def test_income_tax_new_regime(self) -> None:
        tax = lambda income: statutory.annual_tax(TDS, "new", D(income))  # noqa: E731
        self.assertEqual(tax(1200000), 0)
        self.assertEqual(tax(1210000), 10400)       # only what is above the limit, plus cess
        self.assertEqual(tax(2400000), 312000)
        self.assertEqual(tax(5100000), 1227200)     # tax at 50 lakh plus the extra lakh, then cess

    def test_income_tax_old_regime(self) -> None:
        tax = lambda income, age=None: statutory.annual_tax(TDS, "old", D(income), age)  # noqa: E731
        self.assertEqual([tax(500000), tax(1000000), tax(1000000, 65), tax(1000000, 82)], [0, 117000, 114400, 104000])

    def test_surcharge_relief(self) -> None:
        # The Income Tax Department's example: at 51 lakh in the old regime the surcharge is 70,000 after relief.
        before_cess = statutory._slab_tax(TDS["old"]["slabs"], D(5100000)) + 70000
        self.assertEqual(statutory.annual_tax(TDS, "old", D(5100000)), statutory.rupees(before_cess * D("1.04")))

    def test_gratuity(self) -> None:
        g = rule("gratuity")
        self.assertEqual(statutory.gratuity(g, D(26000), 59, False), 0)
        self.assertEqual(statutory.gratuity(g, D(26000), 67, False), 90000)   # 5 years 7 months counts as 6
        self.assertEqual(statutory.gratuity(g, D(26000), 18, True), 22500)
        self.assertEqual(statutory.gratuity(g, D(900000), 360, False), 2000000)

    def test_every_shipped_rule_is_valid(self) -> None:
        for kind, _, _, _, values in statutory.DEFAULT_RULES:
            statutory.validate(kind, values)
        with self.assertRaises(ValueError):
            statutory.validate("pf", {**PF_NEW, "employee_pct": 120})
        with self.assertRaises(ValueError):
            statutory.validate("pt", {"basis": "month", "slabs": [{"above": 100, "amount": 5}, {"above": 50, "amount": 9}]})

    def test_formulas(self) -> None:
        names = {"BASIC": D(1000), "LOP": D(0)}
        self.assertEqual(formulas.evaluate("BASIC * 0.4 + max(10, 20)", names), 420)
        self.assertEqual(formulas.evaluate("500 if LOP == 0 and BASIC > 5 else 0", names), 500)
        for bad in ("__import__('os')", "BASIC ** 9", "BASIC.real", "(lambda: 1)()", "[1]", "BASIC / LOP", "NOPE", "", "1 if", "'a' * 9"):
            with self.assertRaises(ValueError, msg=bad):
                formulas.evaluate(bad, names)
        with self.assertRaises(ValueError):
            formulas.check("1 if BASIC else TYPO", ["BASIC"])


class HRCase(unittest.TestCase):
    def setUp(self) -> None:
        url = os.environ.get("HRMS_TEST_DATABASE_URL")
        if url:  # a throwaway PostgreSQL database, emptied before each test
            import psycopg2
            conn = psycopg2.connect(url)
            conn.autocommit = True
            conn.cursor().execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
            conn.close()
        self.app = ERPApplication(AppConfig.from_env(**({"db_backend": "postgres", "database_url": url} if url else {"db_path": ":memory:"})))
        self.addCleanup(self.app.db.close)
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.ctx = (self.tid, self.cid)
        self.hr, self.fin, self.auth = (self.app.services[k] for k in ("hrms", "finance", "auth"))
        self.admin = self.auth.create_user(self.tid, "admin@example.com", "Admin", "Passw0rd!", roles=["Admin"])
        self.actor = self.admin["id"]
        self.hr.save_settings(*self.ctx, {}, self.actor)
        self.this_month = self.hr.today(*self.ctx).isoformat()[:7]
        self.last_month = next_month(self.this_month, -1)
        self.before = next_month(self.this_month, -2)

    def employee(self, name: str = "Asha Test", amount: Optional[float] = 40000, joined: str = "2020-01-01", profile: Optional[Dict[str, Any]] = None, start: str = "", **extra: Any) -> str:
        eid = self.hr.create_employee(*self.ctx, {"full_name": name, "joined_on": joined, **extra}, self.actor)["id"]
        self.hr.save_profile(*self.ctx, eid, {"pan": "ABCDE1234F", "uan": "123456789012", "account_no": "12345678", "ifsc": "HDFC0001234", "esi_no": "1", **(profile or {})}, self.actor)
        if amount:
            self.pay(eid, amount, start or max(joined, f"{self.before}-01"))
        return eid

    def pay(self, eid: str, amount: float, start: str, basis: str = "gross") -> Dict[str, Any]:
        sid = self.hr.list_structures(*self.ctx)[0]["id"]
        return self.hr.set_salary(*self.ctx, eid, {"structure_id": sid, "amount": amount, "basis": basis, "effective_from": start}, self.actor)

    def run_month(self, period: str, approve: bool = True) -> Dict[str, Any]:
        run = self.hr.create_run(*self.ctx, {"period": period}, self.actor)
        return self.hr.approve_run(*self.ctx, run["id"], {}, self.actor) if approve else run

    def balance(self, code: str) -> float:
        return self.fin.get_account_balance(*self.ctx, code)["balance"]

    def workday(self, period: str, nth: int = 0) -> str:
        start, end = month_range(period)
        days = [start + dt.timedelta(days=n) for n in range((end - start).days + 1)]
        return [d for d in days if d.weekday() != 6][nth].isoformat()

    def call(self, user_email: str, method: str, path: str, body: Any = None) -> Any:
        user = next(u for u in self.auth.list_users(self.tid) if u["email"] == user_email)
        status, _, raw = self.app.handle_api(method, "/api/v1/hrms" + path.split("?")[0], dict(p.split("=") for p in path.split("?")[1:]), {"Authorization": f"Bearer {self.auth.issue_jwt(user)}", "X-Company-ID": self.cid}, body or {})
        return status, json.loads(raw)


class PeopleTest(HRCase):
    def test_reporting_lines_cannot_loop(self) -> None:
        a = self.employee("A", None)
        b = self.employee("B", None, manager_id=a)
        c = self.employee("C", None, manager_id=b)
        with self.assertRaises(ValueError):
            self.hr.update_employee(*self.ctx, a, {"manager_id": c}, self.actor)

    def test_other_company_cannot_be_reached(self) -> None:
        a = self.employee("A", None)
        other = self.app.tenancy.create_company(self.tid, "OTH", "Other")["id"]
        with self.assertRaises(KeyError):
            self.hr.get_employee(self.tid, other, a)

    def test_pay_and_personal_details_stay_private(self) -> None:
        eid = self.employee()
        run = self.run_month(self.last_month)
        for email, role in (("viewer@example.com", "Viewer"), ("auditor@example.com", "Auditor"), ("cfo@example.com", "CFO"), ("pm@example.com", "ProjectManager")):
            self.auth.create_user(self.tid, email, role, "Passw0rd!", roles=[role])
            for path in (f"/employees/{eid}", f"/employees/{eid}/pay", "/pay-runs", f"/pay-runs/{run['id']}", f"/payslips/{run['slips'][0]['id']}", "/loans", "/leave", "/claims", "/approvals"):
                self.assertEqual(self.call(email, "GET", path)[0], 403, f"{role} {path}")
        status, body = self.call("viewer@example.com", "GET", "/directory")
        self.assertEqual(status, 200)
        self.assertNotIn("date_of_birth", body["people"][0])
        self.assertNotIn("40000", json.dumps(self.app.services["audit"].list_logs(self.tid, "hrms_pay_run", None)) + json.dumps(self.app.services["audit"].list_logs(self.tid, "hrms_employee", None)))

    def test_login_gives_self_service_only(self) -> None:
        mine, other = self.employee("Mine"), self.employee("Other")
        got = self.hr.link_login(*self.ctx, mine, {"email": "mine@example.com"}, self.actor)
        self.assertTrue(got["temporary_password"])
        self.assertEqual(self.call("mine@example.com", "GET", "/me")[0], 403)  # not before choosing a password
        login = next(u for u in self.auth.list_users(self.tid) if u["email"] == "mine@example.com")
        self.auth.change_password(self.tid, login["id"], got["temporary_password"], "Own-Passw0rd!")
        run = self.run_month(self.last_month)
        slips = {s["employee_id"]: s["id"] for s in run["slips"]}
        self.assertEqual(self.call("mine@example.com", "GET", "/me")[1]["employee"]["full_name"], "Mine")
        self.assertEqual(self.call("mine@example.com", "GET", f"/me/payslips/{slips[mine]}")[0], 200)
        self.assertEqual(self.call("mine@example.com", "GET", f"/me/payslips/{slips[other]}")[0], 404)
        for path in ("/directory", "/employees", "/pay-runs"):
            self.assertEqual(self.call("mine@example.com", "GET", path)[0], 403)
        self.assertEqual(self.call("mine@example.com", "PUT", "/me", {"address": "New", "full_name": "Hacked"})[0], 200)
        self.assertEqual((self.hr.get_employee(*self.ctx, mine)["address"], self.hr.get_employee(*self.ctx, mine)["full_name"]), ("New", "Mine"))
        self.assertEqual(self.call("admin@example.com", "GET", "/me")[0], 404)


class TimeTest(HRCase):
    def test_punches_become_a_day_once(self) -> None:
        eid = self.employee(biometric_id="77", overtime_eligible=True)
        d = self.workday(self.last_month)
        rows = [{"device_id": "77", "time": f"{d} 09:55"}, {"device_id": "77", "time": f"{d} 20:30"}, {"device_id": "nobody", "time": f"{d} 09:00"}]
        first = self.hr.import_punches(*self.ctx, {"rows": rows}, self.actor)
        self.assertEqual((first["added"], first["problem_count"]), (2, 1))
        self.assertEqual(self.hr.import_punches(*self.ctx, {"csv": f"id,time\n77,{d} 09:55\n77,{d} 20:30"}, self.actor)["repeated"], 2)
        rec = next(p for p in self.hr.attendance_day(*self.ctx, d)["people"] if p["id"] == eid)
        self.assertEqual((rec["state"], rec["late_minutes"], rec["hours"], rec["overtime_minutes"]), ("present", 25, 9.58, 95))

    def test_night_shift_belongs_to_the_day_it_started(self) -> None:
        shift = self.hr.save_shift(*self.ctx, {"name": "Night", "start_time": "22:00", "end_time": "06:00", "full_day_hours": 7, "weekly_offs": [6]}, self.actor)
        self.employee(biometric_id="5", shift_id=shift["id"])
        d = self.workday(self.last_month, 1)
        after = (dt.date.fromisoformat(d) + dt.timedelta(days=1)).isoformat()
        self.hr.import_punches(*self.ctx, {"rows": [{"device_id": "5", "time": f"{d} 21:58"}, {"device_id": "5", "time": f"{after} 06:04"}]}, self.actor)
        rec = self.hr.attendance_day(*self.ctx, d)["people"][0]
        self.assertEqual((rec["state"], rec["hours"], rec["late_minutes"]), ("present", 8.1, 0))

    def test_check_in_away_from_the_site(self) -> None:
        site = self.hr.create_site(*self.ctx, {"name": "Plant", "latitude": 18.52, "longitude": 73.85, "radius_m": 200}, self.actor)
        e = self.hr._employee(self.tid, self.employee(site_id=site["id"]))
        self.assertTrue(self.hr.check_in_out(*self.ctx, e, {"latitude": 18.60, "longitude": 73.85})["outside_site"])
        self.hr.save_settings(*self.ctx, {"outside_site": "refuse"}, self.actor)
        for place in ({}, {"latitude": 18.60, "longitude": 73.85}):
            with self.assertRaises(ValueError):
                self.hr.check_in_out(*self.ctx, e, place)

    def test_leave_uses_balance_and_skips_days_off(self) -> None:
        eid = self.employee()
        types = {t["code"]: t["id"] for t in self.hr.list_leave_types(*self.ctx)}
        self.hr.adjust_leave(*self.ctx, eid, {"leave_type_id": types["EL"], "balance": 6, "note": "Opening"}, self.actor)
        start = dt.date.fromisoformat(f"{self.last_month}-01")
        monday = start + dt.timedelta(days=(7 - start.weekday()) % 7)
        ask = {"leave_type_id": types["EL"], "from_date": monday.isoformat(), "to_date": (monday + dt.timedelta(days=6)).isoformat()}
        leave = self.hr.request_leave(*self.ctx, eid, ask, self.actor)
        self.assertEqual(leave["days"], 6)  # Sunday is not counted
        with self.assertRaises(ValueError):
            self.hr.request_leave(*self.ctx, eid, ask, self.actor)
        self.hr.decide_leave(*self.ctx, leave["id"], {"decision": "approved"}, self.actor)
        balance = lambda: next(b["balance"] for b in self.hr.leave_balances(*self.ctx, eid) if b["code"] == "EL")  # noqa: E731
        self.assertEqual(balance(), 0)
        away = self.hr.approved_leave(*self.ctx, ask["from_date"], ask["to_date"])
        self.assertEqual((len(away), away[0]["fraction"]), (6, 1.0))
        with self.assertRaises(ValueError):
            self.hr.request_leave(*self.ctx, eid, {"leave_type_id": types["EL"], "from_date": (monday + dt.timedelta(days=8)).isoformat()}, self.actor)
        self.hr.cancel_leave(*self.ctx, leave["id"], self.actor)
        self.assertEqual(balance(), 6)

    def test_new_leave_year_drops_what_is_not_carried(self) -> None:
        eid = self.employee("Old Hand", None)
        year = self.hr._leave_year(*self.ctx, self.hr.today(*self.ctx))
        t = self.hr.save_leave_type(*self.ctx, {"code": "XL", "name": "Extra", "days_per_year": 12, "accrual": "yearly", "carry_forward": 5, "starts_on": year.replace(year=year.year - 1).isoformat()}, self.actor)
        got = next(b for b in self.hr.leave_balances(*self.ctx, eid) if b["leave_type_id"] == t["id"])
        self.assertEqual(got["balance"], 17)
        self.assertEqual(next(b for b in self.hr.leave_balances(*self.ctx, eid) if b["leave_type_id"] == t["id"])["balance"], 17)

    def test_nobody_approves_their_own_leave(self) -> None:
        eid = self.employee()
        self.hr.link_login(*self.ctx, eid, {"email": "hr@example.com"}, self.actor)
        me = self.hr.get_employee(*self.ctx, eid)["user_id"]
        lwp = next(t["id"] for t in self.hr.list_leave_types(*self.ctx) if t["code"] == "LWP")
        leave = self.hr.request_leave(*self.ctx, eid, {"leave_type_id": lwp, "from_date": self.workday(self.this_month)}, me)
        with self.assertRaises(PermissionError):
            self.hr.decide_leave(*self.ctx, leave["id"], {"decision": "approved"}, me)
        with self.assertRaises(PermissionError):
            self.hr.team_decide(*self.ctx, me, "leave", leave["id"], {"decision": "approved"})


class PayrollTest(HRCase):
    def test_month_end_to_end(self) -> None:
        eid = self.employee(amount=40000)
        lwp = next(t["id"] for t in self.hr.list_leave_types(*self.ctx) if t["code"] == "LWP")
        for n in (3, 4):
            leave = self.hr.request_leave(*self.ctx, eid, {"leave_type_id": lwp, "from_date": self.workday(self.last_month, n)}, self.actor)
            self.hr.decide_leave(*self.ctx, leave["id"], {"decision": "approved"}, self.actor)
        run = self.run_month(self.last_month)
        slip = run["slips"][0]
        length = month_range(self.last_month)[1].day
        ratio = D(length - 2) / length
        gross = sum(round(D(x) * ratio, 2) for x in (20000, 8000, 12000))
        self.assertEqual(D(str(slip["gross"])), gross)
        self.assertEqual(D(slip["data"]["days"]["unpaid"]), 2)
        wage = min(D(25000), statutory.statutory_wage(round(D(20000) * ratio, 2), gross - round(D(20000) * ratio, 2), {"excluded_cap_pct": 50}))
        pf = statutory.rupees(wage * D("0.12"))
        self.assertEqual(D(slip["data"]["pf"]["employee"]), pf)
        pt = 300 if self.last_month.endswith("-02") else 200
        self.assertEqual(D(str(slip["net"])), gross - pf - pt - D(slip["data"]["esi"]["employee"]))
        # The ledger agrees and balances
        self.assertEqual(self.balance("2300"), slip["net"])
        self.assertEqual(self.balance("6000"), slip["gross"])
        self.assertEqual(self.balance("2330"), pt)
        self.assertEqual(D(str(self.balance("2310"))), D(str(run["totals"]["pf_employee"] + sum(run["totals"][k] for k in ("pension", "employer_pf", "insurance", "admin")))))
        self.assertEqual(run["totals"]["admin"], 500)
        self.hr.pay_run(*self.ctx, run["id"], {}, self.actor)
        self.assertEqual((self.balance("2300"), self.balance("1010")), (0, -slip["net"]))
        # The month is closed for changes
        with self.assertRaises(ValueError):
            self.hr.mark_attendance(*self.ctx, {"employee_ids": [eid], "work_date": self.workday(self.last_month), "status": "absent"}, self.actor)
        with self.assertRaises(ValueError):
            self.hr.reopen_run(*self.ctx, run["id"], {"reason": "x"}, self.actor)

    def test_reopen_puts_everything_back(self) -> None:
        eid = self.employee(amount=40000)
        loan = self.hr.request_loan(*self.ctx, eid, {"amount": 9000, "instalment": 4000, "recover_from": self.before}, self.actor)
        self.hr.decide_loan(*self.ctx, loan["id"], {"decision": "approved"}, self.actor)
        claim = self.hr.submit_claim(*self.ctx, eid, {"spent_on": "2026-01-05", "category": "travel", "description": "Bus", "amount": 500, "project_id": "P1"}, self.actor)
        self.hr.decide_claim(*self.ctx, claim["id"], {"decision": "approved"}, self.actor)
        self.hr.add_input(*self.ctx, {"employee_id": eid, "period": self.last_month, "name": "Bonus", "kind": "earning", "amount": 1000}, self.actor)
        run = self.run_month(self.last_month)
        first = run["slips"][0]
        self.assertEqual((self.balance("1150"), self.balance("6300"), first["reimbursements"]), (5000, 500, 500))
        self.assertEqual(self.hr.project_claims(*self.ctx, "P1")[0]["status"], "paid")
        self.hr.reopen_run(*self.ctx, run["id"], {"reason": "Wrong"}, self.actor)
        self.assertEqual((self.balance("1150"), self.balance("6300"), self.balance("2300"), self.balance("6000")), (9000, 0, 0, 0))
        again = self.hr.approve_run(*self.ctx, run["id"], {}, self.actor)
        self.assertEqual(again["slips"][0]["net"], first["net"])
        self.assertEqual(self.balance("1150"), 5000)

    def test_loan_is_recovered_in_full_and_closed(self) -> None:
        eid = self.employee(amount=40000)
        loan = self.hr.request_loan(*self.ctx, eid, {"amount": 5000, "instalment": 3000, "recover_from": self.before}, self.actor)
        self.hr.decide_loan(*self.ctx, loan["id"], {"decision": "approved"}, self.actor)
        self.run_month(self.before)
        self.run_month(self.last_month)
        self.assertEqual((self.hr.list_loans(*self.ctx)[0]["status"], self.balance("1150")), ("closed", 0))

    def test_approval_refuses_figures_nobody_has_seen(self) -> None:
        eid = self.employee()
        run = self.run_month(self.last_month, approve=False)
        self.hr.add_input(*self.ctx, {"employee_id": eid, "period": self.last_month, "name": "Bonus", "kind": "earning", "amount": 1000}, self.actor)
        with self.assertRaises(ValueError):
            self.hr.approve_run(*self.ctx, run["id"], {}, self.actor)
        self.hr.recalculate_run(*self.ctx, run["id"], {}, self.actor)
        self.assertEqual(self.hr.approve_run(*self.ctx, run["id"], {}, self.actor)["status"], "posted")

    def test_second_person_can_be_required(self) -> None:
        self.employee()
        self.hr.save_settings(*self.ctx, {"second_approver": True}, self.actor)
        run = self.run_month(self.last_month, approve=False)
        with self.assertRaises(PermissionError):
            self.hr.approve_run(*self.ctx, run["id"], {}, self.actor)

    def test_salary_from_cost_to_company_fits(self) -> None:
        for ctc in (180000, 270000, 300000, 480000, 1500000):
            eid = self.employee(f"C{ctc}", None)
            p = self.hr.preview_salary(*self.ctx, eid, {"structure_id": self.hr.list_structures(*self.ctx)[0]["id"], "amount": ctc})
            monthly = p["monthly_gross"] + p["employer_pf"] + p["employer_esi"]
            self.assertLessEqual(monthly, ctc / 12 + 0.01)
            self.assertGreater(monthly, ctc / 12 - 3)

    def test_back_dated_rise_pays_arrears(self) -> None:
        eid = self.employee(amount=40000)
        self.run_month(self.before)
        self.run_month(self.last_month)
        with self.assertRaises(ValueError):
            self.pay(eid, 50000, f"{self.before}-01")  # that month already has a salary that was paid
        self.pay(eid, 50000, f"{self.last_month}-01")
        due = {r["name"].split(",")[0]: (r["period"], r["amount"]) for r in self.hr.list_inputs(*self.ctx)}
        self.assertEqual(due, {"Arrears of basic pay": (self.this_month, 5000), "Arrears of allowances": (self.this_month, 5000)})

    def test_income_tax_is_spread_over_the_year(self) -> None:
        self.employee(amount=200000, start="2020-01-01")
        run = self.run_month(self.last_month)
        d = run["slips"][0]["data"]
        annual = D(d["tax"]["annual_tax"])
        expected = statutory.annual_tax(TDS, "new", D(200000) * (1 + d["tax"]["months_left"]) - 75000)
        self.assertEqual(annual, expected)
        self.assertEqual(D(d["tds"]), statutory.rupees(annual / (1 + d["tax"]["months_left"])))

    def test_missing_pan_costs_twenty_percent(self) -> None:
        # The tax year holds only the months from the first payroll on, so the salary is set for the same yearly income in any month.
        months = (3 - int(self.last_month[5:])) % 12 + 1
        for name, yearly, share in (("Above", 1800000, 20), ("Below", 900000, 0)):  # below the rebate limit no tax is due, with a PAN or without
            eid = self.employee(name, amount=yearly // months, start="2020-01-01")
            self.hr.save_profile(*self.ctx, eid, {"pan": ""}, self.actor)
            slip = next(s for s in self.run_month(self.last_month, approve=False)["slips"] if s["employee_id"] == eid)
            tax = slip["data"]["tax"]
            self.assertEqual(D(tax["annual_tax"]), statutory.rupees(D(tax["taxable_income"]) * share / 100))
            self.assertEqual(any("PAN is missing" in w for w in slip["data"]["warnings"]), share > 0)
            self.hr.delete_run(*self.ctx, slip["run_id"], self.actor)

    def test_final_settlement(self) -> None:
        eid = self.employee(amount=52000, joined="2019-01-01")
        el = next(t["id"] for t in self.hr.list_leave_types(*self.ctx) if t["code"] == "EL")
        last = self.workday(self.last_month, 9)
        self.hr.start_exit(*self.ctx, eid, {"exit_date": last, "exit_reason": "Resigned"}, self.actor)
        self.hr.adjust_leave(*self.ctx, eid, {"leave_type_id": el, "balance": 10, "note": "Opening"}, self.actor)
        run = self.hr.create_run(*self.ctx, {"employee_id": eid}, self.actor)
        lines = {x["code"]: D(x["amount"]) for x in run["slips"][0]["data"]["earnings"]}
        self.assertEqual(lines["LEAVE_PAID"], 10000)
        served = (int(last[:4]) - 2019) * 12 + int(last[5:7]) - 1
        self.assertEqual(lines["GRATUITY"], statutory.gratuity(rule("gratuity"), D(26000), served, False))
        self.hr.approve_run(*self.ctx, run["id"], {}, self.actor)
        self.assertEqual(next(b["balance"] for b in self.hr.leave_balances(*self.ctx, eid) if b["code"] == "EL"), 0)
        other = self.employee("Stays")
        self.assertEqual([s["employee_id"] for s in self.run_month(self.last_month)["slips"]], [other])

    def test_settlement_after_the_month_was_paid(self) -> None:
        eid = self.employee(amount=52000, joined="2019-01-01")
        self.run_month(self.last_month)
        self.hr.start_exit(*self.ctx, eid, {"exit_date": month_range(self.last_month)[1].isoformat(), "exit_reason": "Resigned"}, self.actor)
        run = self.hr.create_run(*self.ctx, {"employee_id": eid}, self.actor)
        lines = {x["code"]: D(x["amount"]) for x in run["slips"][0]["data"]["earnings"]}
        self.assertEqual(lines["BASIC"], 0)
        self.assertGreater(lines["GRATUITY"], 0)
        self.assertEqual(D(run["slips"][0]["data"]["pf"]["employee"]), 0)

    def test_people_without_salary_are_listed_not_lost(self) -> None:
        self.employee("Paid")
        self.employee("Unpaid", None)
        run = self.run_month(self.last_month, approve=False)
        self.assertEqual([s["full_name"] for s in run["totals"]["skipped"]], ["Unpaid"])

    def test_files(self) -> None:
        self.employee("=cmd()", amount=18000)
        self.employee("No bank", profile={"account_no": ""})
        run = self.run_month(self.last_month)
        bank = self.hr.run_file(*self.ctx, run["id"], "bank", self.actor)
        self.assertEqual((bank["rows"], bank["left_out"]), (1, ["No bank"]))
        self.assertIn("'=cmd()", bank["content"])
        ecr = self.hr.run_file(*self.ctx, run["id"], "ecr", self.actor)["content"].split("\r\n")
        self.assertEqual(ecr[0], "123456789012#~#CMD#~#18000#~#9000#~#9000#~#9000#~#1080#~#750#~#330#~#0#~#0")
        for kind in ("pf", "esi", "pt", "tds", "register"):
            self.assertTrue(self.hr.run_file(*self.ctx, run["id"], kind, self.actor)["content"])

    def test_a_new_rate_applies_from_its_date(self) -> None:
        self.employee(amount=40000)
        self.run_month(self.before)
        with self.assertRaises(ValueError):
            self.hr.add_rule(*self.ctx, {"kind": "pf", "effective_from": f"{self.before}-01", "source": "Test", "values": {**PF_NEW, "ceiling": 30000}}, self.actor)
        self.hr.add_rule(*self.ctx, {"kind": "pf", "effective_from": f"{self.last_month}-01", "source": "Test", "values": {**PF_NEW, "employee_pct": 10}}, self.actor)
        self.assertEqual(D(self.run_month(self.last_month)["slips"][0]["data"]["pf"]["employee"]), 2000)

    def test_project_costs(self) -> None:
        eid = self.employee(amount=40000)
        got = next(p for p in self.hr.list_project_employees(*self.ctx) if p["id"] == eid)
        self.assertEqual((got["status"], got["weekly_hours"]), ("active", 48.0))
        self.assertGreater(got["hourly_cost"], 190)

    def test_sample_data(self) -> None:
        self.hr.db.execute("DELETE FROM hrms_settings WHERE tenant_id = ?", (self.tid,))
        self.assertEqual(self.call("admin@example.com", "POST", "/sample-data")[1], {"status": "loaded"})
        self.assertEqual([r["status"] for r in self.hr.list_runs(*self.ctx)], ["paid", "paid"])
        self.assertEqual(self.call("admin@example.com", "GET", "/overview")[1]["people"], 8)
        self.assertEqual({t["status"] for t in self.hr.list_courses(*self.ctx)}, {"done", "planned"})


PDF_FILE = {"filename": "licence.pdf", "content_type": "application/pdf", "content": "JVBERi0xLjQK"}


class LoginCase(HRCase):
    PDF = PDF_FILE

    def login(self, eid: str, email: str) -> None:
        user = self.auth.create_user(self.tid, email, email, "Passw0rd!", roles=[])
        self.hr.link_login(*self.ctx, eid, {"user_id": user["id"]}, self.actor)

    def day(self, step: int) -> str:
        return (self.hr.today(*self.ctx) + dt.timedelta(days=step)).isoformat()


class RecordsTest(LoginCase):
    def test_documents_expire_and_stay_private(self) -> None:
        mine, other = self.employee("Mine", None), self.employee("Other", None)
        self.login(mine, "mine@example.com")
        self.login(other, "other@example.com")
        doc = self.hr.add_document(*self.ctx, mine, {"kind": "licence", "name": "Forklift licence", "expires_on": self.day(10), "file": self.PDF}, self.actor)
        secret = self.hr.add_document(*self.ctx, mine, {"kind": "letter", "name": "Warning", "file": self.PDF, "shared": False}, self.actor)
        self.assertEqual([d["what"] for d in self.hr.overview(*self.ctx)["dates"]], ["Forklift licence"])
        self.assertEqual(self.call("mine@example.com", "GET", f"/me/documents/{doc['id']}/file")[1]["content"], self.PDF["content"])
        self.assertEqual([d["id"] for d in self.call("mine@example.com", "GET", "/me/file")[1]["documents"]], [doc["id"]])
        for email, doc_id in (("other@example.com", doc["id"]), ("mine@example.com", secret["id"])):
            self.assertEqual(self.call(email, "GET", f"/me/documents/{doc_id}/file")[0], 404)
        self.assertEqual(self.call("mine@example.com", "GET", f"/documents/{doc['id']}/file")[0], 403)
        self.hr.add_document(*self.ctx, mine, {"kind": "licence", "name": "Forklift licence", "expires_on": self.day(900), "replaces": doc["id"]}, self.actor)
        self.assertEqual(self.hr.overview(*self.ctx)["dates"], [])
        with self.assertRaises(ValueError):
            self.hr.add_document(*self.ctx, mine, {"kind": "aadhaar", "name": "Aadhaar", "number": "1234 5678 9012"}, self.actor)
        with self.assertRaises(ValueError):
            self.hr.add_document(*self.ctx, mine, {"kind": "other", "name": "Page", "file": {**self.PDF, "content_type": "text/html"}}, self.actor)

    def test_checklists_follow_joining_and_leaving(self) -> None:
        old, new = self.employee("Old", None), self.employee("New", None, joined=self.day(0))
        self.assertEqual(self.hr.list_tasks(self.tid, old), [])
        tasks = self.hr.list_tasks(self.tid, new)
        self.assertEqual(len(tasks), 8)
        self.hr.set_task(*self.ctx, tasks[0]["id"], {}, self.actor)
        self.assertNotIn(tasks[0]["id"], [t["id"] for t in self.hr.open_tasks(*self.ctx)])
        self.hr.start_exit(*self.ctx, old, {"exit_date": self.day(20), "exit_reason": "Resigned"}, self.actor)
        self.assertEqual({t["kind"] for t in self.hr.list_tasks(self.tid, old)}, {"leaving"})
        self.hr.cancel_exit(*self.ctx, old, self.actor)
        self.assertEqual(self.hr.list_tasks(self.tid, old), [])

    def test_asset_has_one_holder(self) -> None:
        a, b = self.employee("A", start=f"{self.last_month}-01"), self.employee("B", None)
        asset = self.hr.save_asset(*self.ctx, {"name": "Laptop", "category": "laptop", "value": 45000}, self.actor)["id"]
        move = lambda **d: self.hr.move_asset(*self.ctx, asset, d, self.actor)  # noqa: E731
        move(action="give", employee_id=a)
        for bad in ({"action": "give", "employee_id": b}, {"action": "retire"}):
            with self.assertRaises(ValueError):
                move(**bad)
        self.hr.start_exit(*self.ctx, a, {"exit_date": month_range(self.last_month)[1].isoformat(), "exit_reason": "Resigned"}, self.actor)
        slip = self.hr.create_run(*self.ctx, {"employee_id": a}, self.actor)["slips"][0]
        self.assertIn("Not returned yet: Laptop", slip["data"]["warnings"])
        move(action="take_back", damaged=True)
        self.assertEqual((self.hr.held_assets(self.tid, a), self.hr.list_assets(*self.ctx)[0]["status"]), ([], "repair"))
        with self.assertRaises(ValueError):
            move(action="give", employee_id=b)
        self.assertEqual(len(self.hr.asset_history(*self.ctx, asset)["moves"]), 1)


class HiringTest(HRCase):
    def candidate(self, openings: int = 1) -> str:
        job = self.hr.save_job(*self.ctx, {"title": "Welder", "openings": openings}, self.actor)["id"]
        with self.assertRaises(ValueError):
            self.hr.save_candidate(*self.ctx, {"job_id": job, "full_name": "Too Early"}, self.actor)
        self.hr.decide_job(*self.ctx, job, {"decision": "approved"}, self.actor)
        return self.hr.save_candidate(*self.ctx, {"job_id": job, "full_name": "Ravi Test", "phone": "9000000000", "expected_ctc": 300000, "file": PDF_FILE}, self.actor)["id"]

    def offer(self, cid: str, ctc: float = 300000) -> Dict[str, Any]:
        self.hr.ensure_defaults(*self.ctx, self.actor)
        return self.hr.make_offer(*self.ctx, cid, {"designation": "Welder", "joining_on": f"{self.this_month}-01", "valid_until": f"{self.this_month}-28", "annual_ctc": ctc, "structure_id": self.hr.list_structures(*self.ctx)[0]["id"]}, self.actor)

    def test_from_request_to_employee(self) -> None:
        boss = self.employee("Boss", None)
        c = self.candidate()
        interview = self.hr.plan_interview(*self.ctx, c, {"interviewer_id": boss, "date": f"{self.this_month}-02", "time": "11:00"}, self.actor)["id"]
        self.hr.finish_interview(*self.ctx, interview, {"rating": 4, "recommend": "yes", "feedback": "Neat welds"}, self.actor)
        self.assertEqual(self.hr.list_candidates(*self.ctx)[0]["rating"], 4)
        first, second = self.offer(c, 280000), self.offer(c)
        states = {o["id"]: o["status"] for o in self.hr.get_candidate(*self.ctx, c)["offers"]}
        self.assertEqual((states[first["id"]], states[second["id"]]), ("withdrawn", "sent"))
        with self.assertRaises(ValueError):
            self.hr.hire(*self.ctx, c, {}, self.actor)
        self.hr.answer_offer(*self.ctx, second["id"], {"answer": "accepted"}, self.actor)
        eid = self.hr.hire(*self.ctx, c, {"manager_id": boss}, self.actor)["employee_id"]
        salary = self.hr.salary_history(*self.ctx, eid)["salaries"][0]
        self.assertEqual((salary["annual_ctc"], salary["monthly_gross"]), (300000, second["salary"]["monthly_gross"]))
        self.assertEqual([d["name"] for d in self.hr.list_documents(self.tid, eid)], ["Résumé"])
        self.assertEqual(self.hr.list_jobs(*self.ctx)[0]["status"], "filled")
        with self.assertRaises(ValueError):
            self.hr.hire(*self.ctx, c, {}, self.actor)

    def test_who_sees_what(self) -> None:
        c = self.candidate()
        self.offer(c)
        self.auth.create_role(self.tid, "Recruiter", ["hrms.write"], "")
        self.auth.create_user(self.tid, "recruiter@example.com", "R", "Passw0rd!", roles=["Recruiter"])
        body = self.call("recruiter@example.com", "GET", f"/candidates/{c}")[1]
        self.assertNotIn("300000", json.dumps(body))
        self.assertEqual(self.call("admin@example.com", "GET", f"/candidates/{c}")[1]["offers"][0]["annual_ctc"], 300000)
        for who in ("Interviewer", "Someone"):
            user = self.auth.create_user(self.tid, f"{who.lower()}@example.com", who, "Passw0rd!", roles=[])
            eid = self.employee(who, None)
            self.hr.link_login(*self.ctx, eid, {"user_id": user["id"]}, self.actor)
            if who == "Interviewer":
                row = self.hr.plan_interview(*self.ctx, c, {"interviewer_id": eid, "date": f"{self.this_month}-02", "time": "11:00"}, self.actor)["id"]
        self.assertEqual(self.call("interviewer@example.com", "GET", f"/me/candidates/{c}/file")[0], 200)
        self.assertEqual(self.call("someone@example.com", "GET", f"/me/candidates/{c}/file")[0], 404)
        mark = {"rating": 3, "recommend": "maybe", "feedback": "Fine"}
        self.assertEqual(self.call("someone@example.com", "POST", f"/me/interviews/{row}/finish", mark)[0], 404)
        self.assertEqual(self.call("interviewer@example.com", "POST", f"/me/interviews/{row}/finish", mark)[0], 200)


class GrowthTest(LoginCase):
    def test_review_from_goals_to_rating(self) -> None:
        boss = self.employee("Boss", None)
        eid = self.employee("Worker", None, manager_id=boss)
        stranger = self.employee("Stranger", None)
        for who, email in ((boss, "boss@example.com"), (eid, "worker@example.com"), (stranger, "stranger@example.com")):
            self.login(who, email)
        self.hr.start_cycle(*self.ctx, {"name": "Yearly", "from_date": "2026-04-01", "to_date": "2027-03-31"}, self.actor)
        rid = next(r["id"] for r in self.hr.list_cycles(*self.ctx)[0]["reviews"] if r["employee_id"] == eid)
        goals = [{"objective": "Quality", "measure": "Rework jobs avoided", "target": 50, "weight": 60}, {"measure": "Machines learnt", "target": 4, "weight": 40}]
        go = lambda who, action, body: self.call(f"{who}@example.com", "POST", f"/me/reviews/{rid}/{action}", body)  # noqa: E731
        self.assertEqual(go("worker", "goals", {"goals": goals[:1]})[0], 400)
        self.assertEqual(go("stranger", "goals", {"goals": goals})[0], 404)
        self.assertEqual(go("worker", "goals", {"goals": goals})[1]["status"], "goals")
        self.assertEqual(go("boss", "goals", {"goals": goals})[1]["status"], "active")
        self.assertEqual(go("worker", "goals", {"goals": goals})[0], 400)
        ids = [g["id"] for g in self.hr.get_review(*self.ctx, rid)["goals"]]
        self.assertEqual(go("worker", "progress", {"goals": [{"id": ids[0], "achieved": 25}]})[1]["goals"][0]["progress"], 50)
        self.assertEqual(go("worker", "submit", {"goals": [{"id": i, "own_rating": 5} for i in ids]})[1]["status"], "submitted")
        self.assertEqual(go("worker", "finish", {"goals": [{"id": i, "rating": 5} for i in ids]})[0], 403)
        self.assertEqual(go("boss", "finish", {"goals": [{"id": ids[0], "rating": 4}, {"id": ids[1], "rating": 3}], "comment": "Good"})[1]["rating"], 3.6)
        self.assertEqual(self.call("worker@example.com", "GET", f"/me/reviews/{rid}")[1]["rating"], 3.6)
        self.hr.reopen_review(*self.ctx, rid, self.actor)
        seen = self.call("worker@example.com", "GET", f"/me/reviews/{rid}")[1]
        self.assertEqual((seen["rating"], seen["comment"], seen["goals"][0]["rating"]), (None, "", None))

    def test_training_certificate_runs_out(self) -> None:
        a, b = self.employee("A", None), self.employee("B", None)
        course = {"title": "Fire safety", "held_on": self.day(-360), "valid_months": 12, "employee_ids": [a, b]}
        first = self.hr.save_course(*self.ctx, course, self.actor)["id"]
        self.hr.record_course(*self.ctx, first, {"people": [{"employee_id": a, "status": "attended", "score": "80%"}]}, self.actor)
        self.assertEqual([(d["full_name"], d["what"]) for d in self.hr.expiring(*self.ctx)], [("A", "Fire safety (training)")])
        again = self.hr.save_course(*self.ctx, {**course, "held_on": self.day(-1), "employee_ids": [a]}, self.actor)["id"]
        self.hr.record_course(*self.ctx, again, {"people": [{"employee_id": a, "status": "attended"}]}, self.actor)
        self.assertEqual(self.hr.expiring(*self.ctx), [])


if __name__ == "__main__":
    unittest.main()
