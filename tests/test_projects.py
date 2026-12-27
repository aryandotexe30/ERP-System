from __future__ import annotations

import datetime as dt
import json
import unittest

from apps.api.app import ERPApplication
from packages.contracts import events_schema
from packages.core.config import AppConfig

TODAY = dt.date.today()


def ago(days):
    return (TODAY - dt.timedelta(days=days)).isoformat()


class ProjectsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.ctx = (self.tid, self.cid)
        s = self.app.services
        self.svc, self.inv, self.fin, self.proc, self.sales = (s[k] for k in ("projects", "inventory", "finance", "procurement", "sales"))
        # Tests decide for themselves whether HR is there.
        s.pop("hrms", None)
        self.user = self.app.auth.create_user(self.tid, "pm@x.in", "Manager", "Password1", ["Admin"])["id"]
        self.main = self.inv.ensure_default_warehouses(*self.ctx)["MAIN"]["id"]
        self.customer = self.sales.create_customer(*self.ctx, "C1", "Customer One")["id"]
        self.asha = self.person("Asha", 200, 500)
        self.ravi = self.person("Ravi", 100, 300)

    def tearDown(self) -> None:
        self.app.db.close()

    def person(self, name, cost=0, rate=0, **kw):
        return self.svc.save_person(*self.ctx, None, {"name": name, "cost_rate": cost, "bill_rate": rate, **kw}, self.user)["id"]

    def project(self, method="fixed", price=100000, active=True, **kw):
        body = {"name": "Job", "customer_id": self.customer, "billing_method": method, "contract_value": price, "start_date": "2027-01-04", **kw}
        p = self.svc.create_project(*self.ctx, body, self.user)
        if active:
            self.svc.set_project_status(*self.ctx, p["id"], {"status": "active"}, self.user)
        return p["id"]

    def task(self, project, name="Task", **kw):
        return self.svc.create_task(*self.ctx, project, {"name": name, **kw}, self.user)["id"]

    def update(self, task, **kw):
        return self.svc.update_task(*self.ctx, task, kw, self.user)

    def plan(self, project):
        return {t["name"]: t for t in self.svc.get_plan(*self.ctx, project)["tasks"]}

    def hours(self, project, hours=8, person=None, task=None, date=None, approve=True, **kw):
        e = self.svc.log_time(*self.ctx, {"project_id": project, "person_id": person or self.asha, "task_id": task, "work_date": date or ago(1), "hours": hours, **kw}, self.user, True)
        if approve:
            self.svc.decide_time(*self.ctx, {"ids": [e["id"]], "decision": "approved"}, self.user)
        return e["id"]

    def money(self, project):
        return self.svc.get_project(*self.ctx, project)["money"]

    def invoice(self, project, **kw):
        return self.svc.create_invoice(*self.ctx, project, kw, self.user)

    def gl(self, code):
        return self.fin.get_account_balance(*self.ctx, code)["balance"]

    def stock(self, sku="PIPE", qty=10, cost=100, price=150, **kw):
        item = self.inv.create_item(*self.ctx, sku, sku.title(), standard_cost=cost, selling_price=price, **kw)["id"]
        self.inv.record_stock_movement(*self.ctx, item, self.main, qty, unit_cost=cost, movement_type="opening", batch_no="B1" if kw.get("track_batch") else None)
        self.fin.post_journal_entry(*self.ctx, [{"account_code": "1200", "debit": qty * cost, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": qty * cost}], "Opening")
        return item

    def assert_stock_matches_ledger(self):
        value = sum(float(r["total_value"]) for r in self.app.db.fetchall("SELECT total_value FROM inv_stock_ledger"))
        self.assertAlmostEqual(value, self.gl("1200"), places=2)


class TestPlanning(ProjectsCase):
    def test_outline_numbers_and_sums(self) -> None:
        p = self.project()
        phase = self.task(p, "Phase")
        self.task(p, "A", parent_id=phase, start_date="2027-01-04", end_date="2027-01-06", est_hours=30, progress_pct=100)
        self.task(p, "B", parent_id=phase, start_date="2027-01-07", end_date="2027-01-12", est_hours=10)
        plan = self.plan(p)
        self.assertEqual([plan[n]["wbs"] for n in ("Phase", "A", "B")], ["1", "1.1", "1.2"])
        top = plan["Phase"]
        self.assertEqual((top["start_date"], top["end_date"], top["est_hours"], top["progress_pct"], top["status"]), ("2027-01-04", "2027-01-12", 40, 75, "in_progress"))
        with self.assertRaisesRegex(ValueError, "sums up"):
            self.update(phase, progress_pct=50)

    def test_moving_a_task_pushes_what_waits_for_it(self) -> None:
        p = self.project()  # Monday 4 January 2027, six-day week
        a = self.task(p, "A", start_date="2027-01-04", end_date="2027-01-06")
        b = self.task(p, "B", start_date="2027-01-04", end_date="2027-01-05", after=[a])
        self.task(p, "Done", kind="milestone", end_date="2027-01-04", after=[b])
        self.assertEqual((self.plan(p)["B"]["start_date"], self.plan(p)["B"]["end_date"]), ("2027-01-07", "2027-01-08"))
        self.assertEqual(self.plan(p)["Done"]["end_date"], "2027-01-08")
        self.assertEqual(self.update(a, end_date="2027-01-09")["moved"], 2)  # Saturday, so B starts on Monday
        self.assertEqual((self.plan(p)["B"]["start_date"], self.plan(p)["Done"]["end_date"]), ("2027-01-11", "2027-01-12"))
        self.update(a, end_date="2027-01-05")
        self.assertEqual(self.plan(p)["B"]["start_date"], "2027-01-11")  # never pulled forward

    def test_circles_are_refused(self) -> None:
        p = self.project()
        a = self.task(p, "A")
        b = self.task(p, "B", after=[a])
        c = self.task(p, "C", after=[b])
        with self.assertRaisesRegex(ValueError, "circle"):
            self.update(a, after=[c])
        with self.assertRaisesRegex(ValueError, "itself"):
            self.update(a, after=[a])
        with self.assertRaisesRegex(ValueError, "under itself"):
            top = self.task(p, "Top")
            under = self.task(p, "Under", parent_id=top)
            self.update(top, parent_id=under)

    def test_critical_path_and_slack(self) -> None:
        p = self.project()
        a = self.task(p, "A", start_date="2027-01-04", end_date="2027-01-05")
        self.task(p, "Long", start_date="2027-01-06", end_date="2027-01-13", after=[a])
        self.task(p, "Short", start_date="2027-01-06", end_date="2027-01-07", after=[a])
        plan = self.plan(p)
        self.assertEqual({n: (t["critical"], t["slack_days"]) for n, t in plan.items()}, {"A": (True, 0), "Long": (True, 0), "Short": (False, 5)})

    def test_progress_and_status_move_together(self) -> None:
        p = self.project()
        t = self.task(p)
        self.assertEqual(self.update(t, progress_pct=100)["status"], "done")
        self.assertEqual(self.update(t, status="in_progress")["progress_pct"], 0)
        self.assertEqual(self.update(t, progress_pct=40)["status"], "in_progress")
        self.assertEqual(self.update(t, status="done")["progress_pct"], 100)

    def test_template_round_trip(self) -> None:
        self.svc.setup(*self.ctx, self.user)
        self.assertEqual(self.svc.setup(*self.ctx, self.user), {"roles_created": [], "templates_added": 0})
        template = next(t for t in self.svc.list_templates(*self.ctx) if t["name"].startswith("Machine"))
        p = self.project("milestone", 100001, active=False, template_id=template["id"])
        plan = self.plan(p)
        self.assertEqual(sum(t["bill_amount"] for t in plan.values()), 100001)
        self.assertEqual(plan["Installation"]["waits_for"][0]["name"], "Material reached site")
        copy = self.svc.template_from_project(*self.ctx, p, {"name": "Copy"}, self.user)
        again = self.plan(self.project("milestone", 100001, active=False, template_id=copy["id"]))
        keys = ("start_date", "end_date", "est_hours", "kind")
        self.assertEqual({n: [t[k] for k in keys] for n, t in again.items()}, {n: [t[k] for k in keys] for n, t in plan.items()})

    def test_finishing_needs_finished_work(self) -> None:
        p = self.project()
        t = self.task(p)
        with self.assertRaisesRegex(ValueError, "not done"):
            self.svc.set_project_status(*self.ctx, p, {"status": "completed"}, self.user)
        self.update(t, status="done")
        entry = self.hours(p, approve=False)
        with self.assertRaisesRegex(ValueError, "not approved"):
            self.svc.set_project_status(*self.ctx, p, {"status": "completed"}, self.user)
        self.svc.decide_time(*self.ctx, {"ids": [entry], "decision": "approved"}, self.user)
        self.svc.set_project_status(*self.ctx, p, {"status": "completed"}, self.user)
        with self.assertRaisesRegex(ValueError, "Reopen"):
            self.hours(p)


class TestHours(ProjectsCase):
    def test_week_grid(self) -> None:
        p = self.project()
        t = self.task(p, assignee_id=self.asha)
        last = (TODAY - dt.timedelta(days=7)).isoformat()
        week = lambda **kw: self.svc.save_week(*self.ctx, {"person_id": self.asha, "week": last, **kw}, self.user, True)  # noqa: E731
        self.assertEqual(self.svc.get_week(*self.ctx, self.asha, last, self.user, True)["suggested"][0]["task_id"], t)
        saved = week(lines=[{"project_id": p, "task_id": t, "hours": [8, 8, 0, 4]}])
        self.assertEqual((saved["total"], saved["open"], len(saved["lines"])), (20, True, 1))
        sent = week(lines=[{"project_id": p, "task_id": t, "hours": [8]}], submit=True)
        self.assertEqual((sent["total"], sent["open"]), (8, False))
        # Saving again only adds: what was sent stays.
        self.assertEqual(week(lines=[{"project_id": p, "task_id": t, "hours": [0, 5]}])["total"], 13)
        with self.assertRaisesRegex(ValueError, "more than a day"):
            week(lines=[{"project_id": p, "task_id": t, "hours": [17]}])
        self.assertEqual(self.svc.get_week(*self.ctx, self.asha, last, self.user, True)["total"], 13)

    def test_people_only_reach_their_own_hours(self) -> None:
        p = self.project()
        login = self.app.auth.create_user(self.tid, "m@x.in", "Member", "Password1", ["Viewer"])["id"]
        with self.assertRaisesRegex(ValueError, "not linked"):
            self.svc.get_week(*self.ctx, None, None, login, False)
        me = self.person("Member", 50, 0, user_id=login)
        self.hours(p)
        mine = self.svc.log_time(*self.ctx, {"project_id": p, "work_date": ago(1), "hours": 2}, login, False)
        self.assertEqual([e["person_id"] for e in self.svc.list_time(*self.ctx, login, False)], [me])
        with self.assertRaisesRegex(ValueError, "your own"):
            self.svc.log_time(*self.ctx, {"project_id": p, "person_id": self.asha, "work_date": ago(1), "hours": 2}, login, False)
        self.svc.delete_time(*self.ctx, mine["id"], login, False)

    def test_sending_back_needs_a_reason(self) -> None:
        p = self.project()
        e = self.hours(p, approve=False)
        with self.assertRaisesRegex(ValueError, "corrected"):
            self.svc.decide_time(*self.ctx, {"ids": [e], "decision": "rejected"}, self.user)
        self.svc.decide_time(*self.ctx, {"ids": [e], "decision": "rejected", "reason": "Wrong job"}, self.user)
        with self.assertRaisesRegex(ValueError, "already decided"):
            self.svc.decide_time(*self.ctx, {"ids": [e], "decision": "approved"}, self.user)
        self.assertEqual(self.money(p)["cost"], 0)

    def test_a_raise_does_not_change_past_cost(self) -> None:
        p = self.project()
        self.hours(p, 10)
        self.svc.save_person(*self.ctx, self.asha, {"cost_rate": 900}, self.user)
        self.assertEqual(self.money(p)["cost"], 2000)


class TestCosts(ProjectsCase):
    def test_material_out_and_back(self) -> None:
        p, item = self.project(), self.stock()
        c = self.svc.issue_material(*self.ctx, p, {"item_id": item, "warehouse_id": self.main, "qty": 6}, self.user)
        self.assertEqual((self.gl("1200"), self.gl("5000"), self.money(p)["cost"]), (400, 600, 600))
        self.svc.return_material(*self.ctx, c["id"], {"qty": 2}, self.user)
        self.assertEqual((self.gl("5000"), self.money(p)["cost"]), (400, 400))
        with self.assertRaisesRegex(ValueError, "Only 4"):
            self.svc.return_material(*self.ctx, c["id"], {"qty": 5}, self.user)
        self.svc.return_material(*self.ctx, c["id"], {"qty": 4}, self.user)
        self.assertEqual((self.gl("5000"), self.money(p)["cost"]), (0, 0))
        self.assert_stock_matches_ledger()
        with self.assertRaises(ValueError):
            self.svc.issue_material(*self.ctx, p, {"item_id": item, "warehouse_id": self.main, "qty": 11}, self.user)
        self.assert_stock_matches_ledger()

    def test_expenses_and_supplier_bills(self) -> None:
        p = self.project()
        spend = lambda **kw: self.svc.add_expense(*self.ctx, p, {"description": "X", "amount": 1000, "tax_rate": 18, **kw}, self.user)  # noqa: E731
        paid = spend(paid_by="bank")
        self.assertEqual((self.gl("5000"), self.gl("1300"), self.gl("1010")), (1000, 180, -1180))
        with self.assertRaisesRegex(ValueError, "supplier"):
            spend(paid_by="bill")
        vendor = self.proc.create_vendor(*self.ctx, "V1", "Vendor")["id"]
        spend(paid_by="bill", vendor_id=vendor, category="subcontract", tds_rate=1)
        self.assertEqual((self.gl("2000"), self.gl("2200")), (1170, 10))
        self.svc.reverse_expense(*self.ctx, paid["id"], self.user)
        self.assertEqual((self.gl("5000"), self.gl("1010"), self.money(p)["cost"]), (1000, 0, 1000))
        summary = next(c for c in self.fin.get_cost_center_summary(*self.ctx) if c["code"].startswith("PRJ"))
        self.assertEqual(summary["actual_spend"], 0)


class TestBilling(ProjectsCase):
    def test_milestones(self) -> None:
        p = self.project("milestone", 100000)
        seen = []
        self.app.events.subscribe(events_schema.PROJ_MILESTONE_BILLED, lambda e: seen.append(e["payload"]["milestones"]))
        a = self.task(p, "Advance", kind="milestone", bill_amount=40000)
        with self.assertRaisesRegex(ValueError, "agreed price"):
            self.task(p, "Too much", kind="milestone", bill_amount=60001)
        with self.assertRaisesRegex(ValueError, "not done"):
            self.invoice(p, milestone_ids=[a])
        self.update(a, status="done")
        self.assertEqual(self.money(p)["ready_to_invoice"], 40000)
        inv = self.invoice(p, milestone_ids=[a])
        self.assertEqual((inv["grand_total"], self.gl("4100"), self.gl("1100"), seen), (47200, 40000, 47200, [["Advance"]]))
        for attempt in (lambda: self.invoice(p, milestone_ids=[a]), lambda: self.update(a, status="todo"), lambda: self.svc.delete_task(*self.ctx, a, self.user)):
            with self.assertRaisesRegex(ValueError, "already invoiced"):
                attempt()

    def test_fixed_price_never_exceeds_the_agreement(self) -> None:
        p = self.project("fixed", 100000)
        self.invoice(p, contract_percent=60)
        with self.assertRaisesRegex(ValueError, "left to invoice"):
            self.invoice(p, contract_amount=40000.01)
        with self.assertRaisesRegex(ValueError, "less than"):
            self.svc.update_project(*self.ctx, p, {"contract_value": 50000}, self.user)
        self.invoice(p, contract_amount=40000)
        self.assertEqual(self.money(p)["billed"], 100000)

    def test_hours_and_costs_charged_as_used(self) -> None:
        p = self.project("time_materials", 0, markup_pct=10)
        self.hours(p, 7.5)
        self.hours(p, 2, person=self.ravi, date=ago(3))
        self.hours(p, 3, is_billable=False)
        self.hours(p, 1, approve=False)
        self.svc.add_expense(*self.ctx, p, {"description": "Travel", "amount": 1000, "paid_by": "cash", "is_billable": True}, self.user)
        m = self.money(p)
        self.assertEqual((m["earned"], m["unbilled"], m["cost"], m["margin"]), (5450, 5450, 3300, 2150))
        self.assertEqual(self.svc.preview_invoice(*self.ctx, p, {"include_hours": True, "cost_ids": "all"})["subtotal"], 5450)
        self.invoice(p, include_hours=True, hours_until=ago(2))
        self.assertEqual(self.money(p)["billed"], 600)
        # A new rate only touches hours not invoiced yet.
        self.svc.save_allocation(*self.ctx, p, {"person_id": self.asha, "end_date": "2027-12-31", "bill_rate": 600}, self.user)
        self.svc.save_person(*self.ctx, self.ravi, {"bill_rate": 999}, self.user)
        self.assertEqual(self.money(p)["earned"], 600 + 4500 + 1100)
        self.invoice(p, include_hours=True, cost_ids="all")
        m = self.money(p)
        self.assertEqual((m["billed"], m["unbilled"], self.gl("4100")), (6200, 0, 6200))
        with self.assertRaisesRegex(ValueError, "Choose what"):
            self.invoice(p, include_hours=True)

    def test_hours_without_a_rate_are_not_invoiced_as_free(self) -> None:
        p = self.project("time_materials", 0)
        self.hours(p, person=self.person("Free", 10))
        with self.assertRaisesRegex(ValueError, "per hour for Free"):
            self.invoice(p, include_hours=True)

    def test_customer_in_another_state_pays_igst(self) -> None:
        other = self.sales.create_customer(*self.ctx, "C2", "Far", gstin="29AAACK9012H1Z3", state_code="29")["id"]
        p = self.project("fixed", 1000, customer_id=other)
        bill = self.invoice(p, contract_percent=100)
        printed = self.svc.get_invoice(*self.ctx, bill["billing_id"])
        self.assertEqual((printed["igst_total"], printed["cgst_total"], printed["customer_gstin"]), (180, 0, "29AAACK9012H1Z3"))

    def test_cancelling_an_invoice_frees_what_was_on_it(self) -> None:
        p = self.project("time_materials", 0)
        self.hours(p, 10)
        bill = self.invoice(p, include_hours=True)
        self.svc.credit_invoice(*self.ctx, bill["billing_id"], {"reason": "Wrong rate"}, self.user)
        m = self.money(p)
        self.assertEqual((m["billed"], m["unbilled"], self.gl("4100"), self.gl("1100")), (0, 5000, 0, 0))
        with self.assertRaisesRegex(ValueError, "already cancelled"):
            self.svc.credit_invoice(*self.ctx, bill["billing_id"], {"reason": "Again"}, self.user)
        bill = self.invoice(p, include_hours=True)
        self.fin.record_payment(*self.ctx, "inbound", "customer", self.customer, 100, invoice_id=bill["invoice_id"])
        with self.assertRaisesRegex(ValueError, "already paid"):
            self.svc.credit_invoice(*self.ctx, bill["billing_id"], {"reason": "No"}, self.user)

    def test_a_locked_period_leaves_nothing_behind(self) -> None:
        p = self.project("time_materials", 0)
        self.hours(p, 10)
        self.fin.lock_period(*self.ctx, TODAY.isoformat())
        with self.assertRaisesRegex(ValueError, "locked"):
            self.invoice(p, include_hours=True)
        self.assertEqual((self.money(p)["unbilled"], self.fin.list_ar_invoices(*self.ctx)), (5000, []))


class TestProfit(ProjectsCase):
    def test_unfinished_work_in_the_ledger(self) -> None:
        p = self.project("fixed", 100000)
        t = self.task(p, est_hours=10)
        self.update(t, progress_pct=30)
        post = lambda: self.svc.post_wip(*self.ctx, None, self.user)  # noqa: E731
        self.assertEqual((post()["unbilled"], self.gl("4100")), (30000, 30000))
        self.assertEqual(post()["updated"], [])
        bill = self.invoice(p, contract_percent=50)  # now 20,000 ahead of the work
        self.assertEqual((self.gl("1110"), self.gl("2050"), self.gl("4100")), (0, 20000, 30000))
        self.svc.credit_invoice(*self.ctx, bill["billing_id"], {"reason": "x"}, self.user)
        self.assertEqual((self.gl("1110"), self.gl("2050"), self.gl("4100")), (30000, 0, 30000))
        self.assertTrue(self.fin.trial_balance(*self.ctx)["balanced"])

    def test_budgeted_costs_of_an_hourly_job_are_income_too(self) -> None:
        p = self.project("time_materials", 0, markup_pct=10)
        self.svc.update_project(*self.ctx, p, {"budgets": {"material": 1000}}, self.user)
        p = self.svc.get_project(*self.ctx, p)
        self.assertEqual((p["money"]["forecast_cost"], p["money"]["forecast_income"], p["money"]["forecast_margin"]), (1000, 1100, 100))
        self.assertFalse([a for a in p["alerts"] if a["kind"] == "money"])

    def test_forecast_and_budget_alerts(self) -> None:
        p = self.project("fixed", 10000, budgets={"labour": 1000, "material": 5000})
        t = self.task(p, assignee_id=self.asha, est_hours=40)
        self.hours(p, 20, task=t)
        self.update(t, progress_pct=50)
        m = self.money(p)
        # 4,000 spent, 4,000 of work left, and 5,000 of material still to buy
        self.assertEqual((m["cost"], m["forecast_cost"], m["forecast_margin"], m["earned"], m["margin"]), (4000, 13000, -3000, 5000, 1000))
        alerts = " / ".join(a["text"] for a in self.svc.get_project(*self.ctx, p)["alerts"])
        self.assertIn("loss of ₹3,000", alerts)
        self.assertIn("Team hours are ₹3,000 over budget", alerts)

    def test_capacity(self) -> None:
        monday = TODAY + dt.timedelta(days=7 - TODAY.weekday())
        day = lambda n: (monday + dt.timedelta(days=n)).isoformat()  # noqa: E731
        p, q = self.project(), self.project()
        self.task(p, assignee_id=self.asha, start_date=day(0), end_date=day(8), est_hours=80)  # 8 working days
        self.svc.save_allocation(*self.ctx, q, {"person_id": self.asha, "start_date": day(0), "end_date": day(5), "hours_per_week": 12}, self.user)
        weeks = next(x for x in self.svc.capacity(*self.ctx, day(0), 2)["people"] if x["name"] == "Asha")["weeks"]
        self.assertEqual([(w["planned"], w["available"], w["over"]) for w in weeks], [(72, 48, True), (20, 48, False)])

    def test_sample_data(self) -> None:
        from packages.modules.projects.demo import load_sample_data
        load_sample_data(self.svc, *self.ctx, self.user)
        self.assertEqual(len(self.svc.list_projects(*self.ctx)), 4)
        self.assert_stock_matches_ledger()
        self.assertTrue(self.fin.trial_balance(*self.ctx)["balanced"])


class TestFromSales(ProjectsCase):
    """An order or quote done as a project is billed once, by the project."""

    def setUp(self) -> None:
        super().setUp()
        self.item = self.inv.create_item(*self.ctx, sku="PUMP", name="Pump set", selling_price=1000, standard_cost=600)["id"]
        self.inv.record_stock_movement(*self.ctx, item_id=self.item, warehouse_id=self.main, qty_delta=10, unit_cost=600, movement_type="opening")
        self.lines = [{"item_id": self.item, "qty": 2, "unit_price": 1000, "tax_rate": 12}]

    def order(self):
        return self.sales.create_sales_order(*self.ctx, self.customer, self.lines, warehouse_id=self.main)

    def start(self, kind, source, **kw):
        return self.svc.create_project(*self.ctx, {"name": "Job", "billing_method": "fixed", "start_date": "2027-01-04", "source_kind": kind, "source_id": source, **kw}, self.user)

    def free(self):
        return self.inv.get_stock_balance(*self.ctx, self.item, self.main)["available"]

    def test_an_order_is_billed_only_by_its_project(self) -> None:
        order = self.order()
        self.assertEqual(self.free(), 8)
        p = self.start("order", order["id"])
        self.assertEqual((p["customer_id"], p["contract_value"], p["tax_rate"], p["source_no"]), (self.customer, 2000, 12, order["order_no"]))
        self.assertEqual(self.free(), 10)
        self.assertEqual(self.svc.sales_source(*self.ctx, "order", order["id"])["project_id"], p["id"])
        with self.assertRaisesRegex(ValueError, "billed as a project"):
            self.sales.deliver_and_invoice(*self.ctx, order["id"], self.main)
        with self.assertRaisesRegex(ValueError, "Cancel the project first"):
            self.sales.cancel_sales_order(*self.ctx, order["id"])
        with self.assertRaisesRegex(ValueError, "already being done"):
            self.start("order", order["id"])
        self.svc.set_project_status(*self.ctx, p["id"], {"status": "active"}, self.user)
        self.svc.create_invoice(*self.ctx, p["id"], {"contract_percent": 100}, self.user)
        with self.assertRaisesRegex(ValueError, "has invoices"):
            self.svc.set_project_status(*self.ctx, p["id"], {"status": "cancelled"}, self.user)

    def test_a_billed_or_cancelled_order_cannot_become_a_project(self) -> None:
        sent, gone = self.order(), self.order()
        self.sales.deliver_and_invoice(*self.ctx, sent["id"], self.main, quantities={sent["lines"][0]["id"]: 1})
        self.sales.cancel_sales_order(*self.ctx, gone["id"])
        for order, why in ((sent, "delivered and billed"), (gone, "is cancelled")):
            with self.assertRaisesRegex(ValueError, why):
                self.start("order", order["id"])
        self.assertEqual(self.svc.list_projects(*self.ctx), [])

    def test_cancelling_the_project_opens_the_order_again(self) -> None:
        order = self.order()
        p = self.start("order", order["id"])
        self.svc.set_project_status(*self.ctx, p["id"], {"status": "cancelled"}, self.user)
        self.sales.deliver_and_invoice(*self.ctx, order["id"], self.main)
        with self.assertRaisesRegex(ValueError, "delivered and billed"):
            self.svc.set_project_status(*self.ctx, p["id"], {"status": "active"}, self.user)

    def test_a_quote_becomes_a_project_or_an_order_but_not_both(self) -> None:
        quote = self.sales.create_quotation(*self.ctx, self.customer, self.lines, discount_pct=10)
        p = self.start("quote", quote["id"])
        self.assertEqual(p["contract_value"], 1800)  # after the discount
        with self.assertRaisesRegex(ValueError, "billed as a project"):
            self.sales.convert_quotation(*self.ctx, quote["id"])
        with self.assertRaisesRegex(ValueError, "customer stays"):
            self.svc.update_project(*self.ctx, p["id"], {"billing_method": "non_billable"}, self.user)
        self.svc.set_project_status(*self.ctx, p["id"], {"status": "cancelled"}, self.user)
        self.sales.convert_quotation(*self.ctx, quote["id"])
        with self.assertRaisesRegex(ValueError, "already has a sales order"):
            self.start("quote", quote["id"])

    def test_items_with_different_gst_need_a_choice(self) -> None:
        self.lines.append({**self.lines[0], "tax_rate": 18})
        order = self.order()
        with self.assertRaisesRegex(ValueError, "different GST rates"):
            self.start("order", order["id"])
        self.assertEqual(self.sales.get_sales_order(self.tid, order["id"])["status"], "confirmed")  # nothing half done
        self.assertEqual(self.start("order", order["id"], tax_rate=18)["tax_rate"], 18)


class FakeHR:
    def __init__(self) -> None:
        self.cost = 250

    def list_project_employees(self, tid, cid):
        return [
            {"id": "e1", "employee_code": "E1", "full_name": "Asha", "user_id": None, "department": "Ops", "designation": "Lead", "status": "active", "weekly_hours": 40, "hourly_cost": self.cost},
            {"id": "e2", "employee_code": "E2", "full_name": "Old", "user_id": None, "department": "", "designation": "", "status": "left", "weekly_hours": 40, "hourly_cost": None}]

    def approved_leave(self, tid, cid, start, end):
        monday = dt.date.fromisoformat(start)
        return [{"employee_id": "e1", "date": monday.isoformat(), "fraction": 1}, {"employee_id": "e1", "date": (monday + dt.timedelta(days=1)).isoformat(), "fraction": 0.5}]

    def project_claims(self, tid, cid, project_id):
        return [{"id": "c1", "claim_no": "EXP-1", "employee_id": "e1", "employee_name": "Asha", "spent_on": ago(1), "category": "Travel", "description": "Bus", "amount": 120, "status": "paid"}]


class TestWithHR(ProjectsCase):
    def test_employees_leave_and_claims(self) -> None:
        self.app.services["hrms"] = FakeHR()
        people = {p["name"]: p for p in self.svc.list_people(*self.ctx)}
        self.assertEqual(set(people), {"Asha", "Ravi"})
        self.assertEqual((people["Asha"]["id"], people["Asha"]["cost_rate"], people["Asha"]["bill_rate"], people["Asha"]["weekly_hours"]), (self.asha, 250, 500, 40))
        self.svc.save_person(*self.ctx, self.asha, {"bill_rate": 700, "cost_rate": 1}, self.user)
        self.assertEqual({p["name"]: (p["cost_rate"], p["bill_rate"]) for p in self.svc.list_people(*self.ctx)}["Asha"], (250, 700))
        week = next(p for p in self.svc.capacity(*self.ctx, weeks=1)["people"] if p["name"] == "Asha")["weeks"][0]
        self.assertEqual((week["available"], week["leave_days"]), (30, 1.5))
        p = self.project()
        self.assertEqual((self.money(p)["cost"], self.svc.list_costs(*self.ctx, p)[0]["claim_no"]), (120, "EXP-1"))


class TestAccess(ProjectsCase):
    def call(self, token, method, path, body=None):
        status, _, raw = self.app.handle_api(method, "/api/v1/projects" + path, {}, {"Authorization": f"Bearer {token}"}, body)
        return status, json.loads(raw)

    def test_taking_an_order_needs_the_right_to_change_sales(self) -> None:
        self.app.auth.create_user(self.tid, "p@x.in", "Planner", "Password1", ["ProjectManager"])
        token = self.app.auth.authenticate(self.tid, "p@x.in", "Password1")["access_token"]
        self.assertEqual(self.call(token, "POST", "/projects", {"source_kind": "order", "source_id": "x"})[0], 403)
        self.assertEqual(self.call(token, "GET", "/sales-source")[0], 403)

    def test_a_manager_without_a_timesheet_sees_nobody_elses(self) -> None:
        week = self.svc.get_week(*self.ctx, None, None, self.user, True)
        self.assertEqual((week["person"], week["lines"]), (None, []))

    def test_team_members_see_plans_but_no_money(self) -> None:
        self.svc.setup(*self.ctx, self.user)
        p = self.project("milestone", 5000)
        member = self.app.auth.create_user(self.tid, "t@x.in", "Team", "Password1", ["ProjectMember"])
        me = self.person("Team", 77, 88, user_id=member["id"])
        mine, other = self.task(p, "Mine", assignee_id=me), self.task(p, "Other")
        self.hours(p)
        token = self.app.auth.issue_jwt(member)
        boss = self.app.auth.issue_jwt(self.app.auth.get_user(self.tid, self.user))
        self.assertEqual(self.call(boss, "GET", f"/projects/{p}")[1]["money"]["cost"], 1600)
        for path in ("/summary", "/projects", f"/projects/{p}", "/people", "/capacity", f"/projects/{p}/costs", "/time"):
            status, data = self.call(token, "GET", path)
            text = json.dumps(data)
            self.assertEqual(status, 200, path)
            for word in ("cost_rate", "bill_rate", "contract_value", "margin", "₹"):
                self.assertNotIn(word, text, path)
        for method, path in (("GET", f"/projects/{p}/billing"), ("POST", f"/projects/{p}/invoices"), ("POST", "/time/decide"), ("POST", "/people"), ("PUT", f"/tasks/{mine}")):
            self.assertEqual(self.call(token, method, path, {})[0], 403, path)
        self.assertEqual(self.call(token, "POST", f"/tasks/{mine}/progress", {"status": "done"})[0], 200)
        self.assertEqual(self.call(token, "POST", f"/tasks/{other}/progress", {"status": "done"})[0], 400)

    def test_other_companies_stay_apart(self) -> None:
        p = self.project()
        other = self.app.tenancy.create_company(self.tid, "B", "Other Ltd")["id"]
        with self.assertRaises(KeyError):
            self.svc.get_project(self.tid, other, p)
        self.assertEqual(self.svc.list_projects(self.tid, other), [])


if __name__ == "__main__":
    unittest.main()
