from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from unittest import mock

from apps.api.app import ERPApplication
from packages.contracts import events_schema
from packages.core.config import AppConfig
from packages.modules.support_cmms import worktime
from packages.modules.support_cmms.demo import load_sample_data

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
MONDAY = "2026-12-28T04:30:00+00:00"  # 10:00 in India


class SupportCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:", storage_dir=self.tmp.name))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.ctx = (self.tid, self.cid)
        s = self.app.services
        self.svc, self.inv, self.fin, self.sales = (s[k] for k in ("cmms", "inventory", "finance", "sales"))
        self.at(MONDAY)
        self.svc.setup(*self.ctx)
        self.admin, self.tech, self.agent = (
            self.app.auth.create_user(self.tid, f"{role.lower()}@x.in", role, "Password1", [role])["id"] for role in ("Admin", "ServiceTechnician", "SupportAgent"))
        self.main = self.inv.ensure_default_warehouses(*self.ctx)["MAIN"]["id"]
        self.pump = self.inv.create_item(*self.ctx, "PUMP", "Pump", standard_cost=4000, selling_price=8000)["id"]
        self.seal = self.inv.create_item(*self.ctx, "SEAL", "Seal", standard_cost=100, selling_price=180)["id"]
        self.inv.record_stock_movement(*self.ctx, self.seal, self.main, 50, unit_cost=100, movement_type="opening")
        self.customer = self.sales.create_customer(*self.ctx, "C1", "Customer One", "one@x.in", "98200 11111", state_code="29")["id"]
        self.other = self.sales.create_customer(*self.ctx, "C2", "Customer Two", "two@x.in", "98200 22222")["id"]
        self.svc.save_settings(*self.ctx, {"labour_cost_rate": 300, "labour_charge_rate": 600, "visit_charge": 500}, self.admin)

    def tearDown(self) -> None:
        mock.patch.stopall()
        self.app.db.close()
        self.tmp.cleanup()

    def at(self, moment: str) -> None:
        """Set the clock the module reads."""
        mock.patch.stopall()
        self.clock = moment
        mock.patch("packages.modules.support_cmms.common.utc_now_iso", lambda: moment).start()
        mock.patch("packages.modules.support_cmms.worktime.today", lambda: worktime.parse(moment).astimezone(worktime.IST).date().isoformat()).start()

    def later(self, **kw) -> None:
        self.at(worktime.stamp(worktime.parse(self.clock) + dt.timedelta(**kw)))

    def day(self, n: int) -> str:
        return worktime.add_days(self.svc.today(), n)

    def asset(self, **kw):
        return self.svc.create_assets(*self.ctx, {"kind": "customer", "customer_id": self.customer, "name": "Pump set", **kw}, self.admin)

    def machine(self, **kw):
        return self.svc.create_assets(*self.ctx, {"kind": "plant", "name": "Lathe", **kw}, self.admin)

    def ticket(self, **kw):
        return self.svc.create_ticket(*self.ctx, {"customer_id": self.customer, "subject": "Pump leaks", **kw}, self.agent)

    def job(self, **kw):
        return self.svc.create_job(*self.ctx, {"title": "Fix it", **kw}, self.admin)

    def contract(self, assets, **kw):
        c = self.svc.create_contract(*self.ctx, {
            "customer_id": self.customer, "coverage": "comprehensive", "start_on": self.svc.today(), "value": 10000, "asset_ids": [a["id"] for a in assets], **kw}, self.admin)
        return self.svc.activate_contract(*self.ctx, c["id"], self.admin)

    def finish(self, job, **kw):
        return self.svc.complete_job(*self.ctx, job["id"], {"work_done": "Done", "signed_by": "Owner", "signature": PNG, **kw}, self.admin)

    def gl(self, code):
        return self.fin.get_account_balance(*self.ctx, code)["balance"]

    def request(self, user, method, path, body=None):
        token = self.app.auth.issue_jwt(self.app.auth.get_user(self.tid, user))
        path, _, query = path.partition("?")
        params = dict(q.split("=") for q in query.split("&") if q)
        status, _, payload = self.app.handle_api(method, "/api/v1/support" + path, params, {"Authorization": f"Bearer {token}"}, body)
        return status, json.loads(payload)


class TestWorkingTime(unittest.TestCase):
    policy = {"round_the_clock": 0, "day_start": "09:30", "day_end": "18:30", "working_days": "1,2,3,4,5,6", "holidays": ["2026-12-29"]}

    def test_due_time_skips_nights_sundays_and_holidays(self) -> None:
        start = "2026-12-26T17:30:00+05:30"  # a Saturday
        for minutes, due in ((60, "2026-12-26T18:30:00+05:30"), (120, "2026-12-28T10:30:00+05:30"), (630, "2026-12-30T10:00:00+05:30")):
            self.assertEqual(worktime.due_after(self.policy, start, minutes), worktime.stamp(worktime.parse(due)))

    def test_minutes_between_is_the_reverse(self) -> None:
        start = "2026-12-26T17:30:00+05:30"
        for minutes in (1, 60, 61, 700, 5000):
            self.assertEqual(worktime.minutes_between(self.policy, start, worktime.due_after(self.policy, start, minutes)), minutes)
        self.assertEqual(worktime.minutes_between(self.policy, "2026-12-27T10:00:00+05:30", "2026-12-27T20:00:00+05:30"), 0)

    def test_month_ends(self) -> None:
        self.assertEqual(worktime.add_months("2026-01-31", 1), "2026-02-28")
        self.assertEqual(worktime.add_months("2026-11-30", 3), "2027-02-28")


class TestTickets(SupportCase):
    def test_promised_times_follow_priority(self) -> None:
        t = self.ticket(priority="urgent")
        self.assertEqual((t["respond_due"], t["resolve_due"]), ("2026-12-28T05:30:00+00:00", "2026-12-28T12:30:00+00:00"))
        t = self.svc.update_ticket(*self.ctx, t["id"], {"priority": "high"}, self.agent)
        self.assertEqual(t["respond_due"], "2026-12-28T08:30:00+00:00")

    def test_waiting_for_the_customer_stops_the_clock(self) -> None:
        t = self.ticket(priority="urgent")
        t = self.svc.reply(*self.ctx, t["id"], {"body": "Please send a photo", "wait": True}, self.agent)
        self.assertEqual((t["status"], t["clocks"]["respond"], t["clocks"]["resolve"]), ("waiting", "met", "paused"))
        self.later(hours=24)
        self.assertEqual(self.svc.get_ticket(*self.ctx, t["id"])["clocks"]["resolve"], "paused")
        t = self.svc.set_ticket_status(*self.ctx, t["id"], {"status": "in_progress"}, self.agent)
        self.assertEqual(t["resolve_due"], "2026-12-29T12:30:00+00:00")
        t = self.svc.resolve_ticket(*self.ctx, t["id"], {"resolution": "New seal"}, self.agent)
        self.assertEqual(t["clocks"]["resolve"], "met")

    def test_a_note_is_not_an_answer(self) -> None:
        t = self.svc.reply(*self.ctx, self.ticket()["id"], {"body": "Check the invoice", "internal": True}, self.agent)
        self.assertIsNone(t["first_response_at"])

    def test_reopening_counts_only_time_worked(self) -> None:
        t = self.ticket(priority="urgent")
        self.later(hours=1)
        self.svc.resolve_ticket(*self.ctx, t["id"], {"resolution": "x"}, self.agent)
        self.later(hours=24)
        t = self.svc.set_ticket_status(*self.ctx, t["id"], {"status": "in_progress", "reason": "Leaks again"}, self.agent)
        self.assertEqual((t["reopened"], t["resolve_due"], t["resolved_at"]), (1, "2026-12-29T12:30:00+00:00", None))

    def test_escalation_fires_once(self) -> None:
        policy = self.svc.list_policies(*self.ctx)[0]
        rules = [{"clock": "respond", "at_pct": 100, "action": "reassign", "user_id": self.admin}, {"clock": "resolve", "at_pct": 50, "action": "raise_priority"}]
        self.svc.save_policy(*self.ctx, policy["id"], {**policy, "working_days": [1, 2, 3, 4, 5, 6], "escalations": rules}, self.admin)
        t = self.ticket(priority="high", assigned_to=self.agent)
        self.assertEqual(self.svc.run_checks(*self.ctx)["escalations"], 0)
        self.later(hours=5)
        self.assertEqual(self.svc.run_checks(*self.ctx)["escalations"], 1)
        self.assertEqual(self.svc.get_ticket(*self.ctx, t["id"])["assigned_to"], self.admin)
        self.later(hours=24)
        self.assertEqual(self.svc.run_checks(*self.ctx)["escalations"], 1)
        self.assertEqual(self.svc.run_checks(*self.ctx)["escalations"], 0)
        self.assertEqual(self.svc.get_ticket(*self.ctx, t["id"])["priority"], "urgent")

    def test_resolved_tickets_close_after_a_week(self) -> None:
        t = self.svc.resolve_ticket(*self.ctx, self.ticket()["id"], {"resolution": "x"}, self.agent)
        for days, status in ((6, "resolved"), (1, "closed")):
            self.later(days=days)
            self.svc.run_checks(*self.ctx)
            self.assertEqual(self.svc.get_ticket(*self.ctx, t["id"])["status"], status)

    def test_intake_ignores_repeats_and_threads_replies(self) -> None:
        mail = {"channel": "email", "from_email": "One@x.in", "from_name": "Asha", "subject": "Motor hot", "body": "It trips", "external_id": "<1@x>"}
        first = self.svc.intake(*self.ctx, mail, self.admin)
        self.assertEqual((first["result"], first["ticket"]["customer_id"]), ("created", self.customer))
        self.assertEqual(self.svc.intake(*self.ctx, mail, self.admin)["result"], "repeat")
        number = first["ticket"]["ticket_no"]
        answer = self.svc.intake(*self.ctx, {**mail, "external_id": "<2@x>", "subject": f"Re: [{number}] Motor hot", "body": "Any news?"}, self.admin)
        self.assertEqual((answer["result"], answer["ticket"]["id"]), ("added", first["ticket"]["id"]))
        stranger = self.svc.intake(*self.ctx, {"channel": "email", "from_email": "bad@y.in", "subject": f"Re: {number}", "body": "Hello"}, self.admin)
        self.assertEqual(stranger["result"], "created")

    def test_portal_shows_only_the_customers_own_side(self) -> None:
        t = self.svc.portal_create_ticket(*self.ctx, self.customer, {"subject": "Leak", "description": "Drops", "contact_name": "Asha"})
        self.svc.reply(*self.ctx, t["id"], {"body": "They pay late", "internal": True}, self.agent)
        self.svc.reply(*self.ctx, t["id"], {"body": "We are coming", "wait": True}, self.agent)
        self.assertEqual(self.svc.portal_reply(*self.ctx, self.customer, t["id"], "Thanks", "Asha")["status"], "in_progress")
        seen = self.svc.portal_get_ticket(*self.ctx, self.customer, t["id"])
        self.assertEqual([(m["text"], m["from_customer"]) for m in seen["messages"]], [("We are coming", False), ("Thanks", True)])
        self.assertEqual(set(seen), {"id", "number", "subject", "description", "status", "priority", "created_at", "updated_at", "messages"})
        self.assertEqual(self.svc.portal_list_tickets(*self.ctx, self.other), [])
        for customer in (self.other, ""):
            with self.assertRaises(KeyError):
                self.svc.portal_get_ticket(*self.ctx, customer, t["id"])
            with self.assertRaises(KeyError):
                self.svc.portal_reply(*self.ctx, customer, t["id"], "x", "y")

    def test_created_event(self) -> None:
        seen = []
        self.app.events.subscribe(events_schema.CMMS_TICKET_CREATED, lambda e: seen.append(e["payload"]["ticket_no"]))
        number = self.ticket()["ticket_no"]
        self.assertEqual(seen, [number])

    def test_search_finds_other_forms_of_a_word(self) -> None:
        self.svc.save_article(*self.ctx, None, {"title": "Pump leaking at the seal", "body": "Change the seal."}, self.agent)
        self.svc.save_article(*self.ctx, None, {"title": "Billing dates", "body": "Ask accounts."}, self.agent)
        self.assertEqual([a["title"] for a in self.ticket()["articles"]], ["Pump leaking at the seal"])


class TestEquipment(SupportCase):
    def test_warranty_counts_from_installation(self) -> None:
        self.svc.set_warranty_term(*self.ctx, {"item_id": self.pump, "months": 12}, self.admin)
        a = self.asset(item_id=self.pump, serial_no="S1", installed_on="2026-01-15")
        self.assertEqual((a["warranty_end"], a["cover"]["kind"]), ("2027-01-14", "warranty"))
        self.at("2027-01-14T19:00:00+00:00")  # already the 15th in India
        self.assertEqual(self.svc.get_asset(*self.ctx, a["id"])["cover"]["kind"], "none")

    def test_serials(self) -> None:
        self.assertEqual(self.asset(item_id=self.pump, serial_nos="A1, A2\nA3")["added"], 3)
        with self.assertRaisesRegex(ValueError, "already registered"):
            self.asset(item_id=self.pump, serial_no="A2")
        self.assertEqual([a["serial_no"] for a in self.svc.lookup(*self.ctx, "a2")["assets"]], ["A2"])

    def test_delivery_registers_units_under_warranty(self) -> None:
        self.svc.set_warranty_term(*self.ctx, {"item_id": self.pump, "months": 12}, self.admin)
        self.inv.record_stock_movement(*self.ctx, self.pump, self.main, 5, unit_cost=4000, movement_type="opening")
        order = self.sales.create_sales_order(
            *self.ctx, self.customer, [{"item_id": i, "description": "x", "qty": 2, "unit_price": 8000} for i in (self.pump, self.seal)], warehouse_id=self.main)
        self.at(worktime.utc_now_iso())  # Sales uses the real date
        self.sales.deliver_and_invoice(*self.ctx, order["id"], self.main)
        units = self.svc.list_assets(*self.ctx)
        self.assertEqual([(a["name"], a["customer_name"], a["cover"]["kind"]) for a in units], [("Pump", "Customer One", "warranty")] * 2)

    def test_condition_limit_and_trend_open_one_job(self) -> None:
        a = self.svc.create_point(*self.ctx, self.machine()["id"], {"name": "Vibration", "unit": "mm/s", "kind": "condition", "max_value": 9}, self.admin)
        point = a["points"][0]["id"]
        for value in (3.0, 3.5, 4.1, 4.6):  # about 11 days left at the end, inside the 14 days of warning only on the last
            self.assertEqual(self.svc.list_jobs(*self.ctx), [])
            self.svc.add_reading(*self.ctx, point, {"value": value}, self.tech)
            self.later(days=1)
        (job,) = self.svc.list_jobs(*self.ctx)
        self.assertEqual((job["kind"], job["title"]), ("predictive", "Vibration is heading for its limit"))
        self.assertEqual(self.svc.add_reading(*self.ctx, point, {"value": 10}, self.tech)["jobs"], [])
        self.finish(job)
        self.later(days=1)
        self.assertEqual(self.svc.add_reading(*self.ctx, point, {"value": 3}, self.tech)["point"]["outlook"]["state"], "ok")
        self.later(days=1)
        self.assertEqual(len(self.svc.add_reading(*self.ctx, point, {"value": 9.5}, self.tech)["jobs"]), 1)

    def test_noise_is_not_a_trend(self) -> None:
        a = self.svc.create_point(*self.ctx, self.machine()["id"], {"name": "Temp", "kind": "condition", "max_value": 80}, self.admin)
        for value in (60, 75, 58, 76, 61, 74):
            self.svc.add_reading(*self.ctx, a["points"][0]["id"], {"value": value}, self.tech)
            self.later(days=1)
        self.assertEqual(self.svc.list_jobs(*self.ctx), [])

    def test_meter_cannot_go_down(self) -> None:
        a = self.svc.create_point(*self.ctx, self.machine()["id"], {"name": "Hours", "kind": "meter"}, self.admin)
        self.svc.add_reading(*self.ctx, a["points"][0]["id"], {"value": 100}, self.tech)
        with self.assertRaisesRegex(ValueError, "cannot go down"):
            self.svc.add_reading(*self.ctx, a["points"][0]["id"], {"value": 90}, self.tech)


class TestContracts(SupportCase):
    def test_bills_add_up_and_carry_the_right_gst(self) -> None:
        c = self.contract([self.asset()], bill_months=3, value=10000.01)
        self.assertEqual([b["amount"] for b in c["bills"]], [2500.0, 2500.0, 2500.0, 2500.01])
        self.assertEqual(c["bills"][1]["due_on"], "2027-03-28")
        c = self.svc.bill_contract(*self.ctx, c["bills"][0]["id"], self.admin)
        inv = self.fin.get_ar_invoice(self.tid, c["bills"][0]["invoice_id"])
        self.assertEqual((float(inv["igst_total"]), float(inv["cgst_total"])), (450.0, 0.0))
        self.assertEqual(self.gl("4100"), 2500.0)
        with self.assertRaisesRegex(ValueError, "already billed"):
            self.svc.bill_contract(*self.ctx, c["bills"][0]["id"], self.admin)

    def test_every_paid_visit_happens_inside_the_contract(self) -> None:
        for visits in (1, 4, 12):
            with self.subTest(visits=visits):
                self.at(MONDAY)
                c, done = self.contract([self.asset()], visits_per_year=visits), 0
                for _ in range(80):
                    self.svc.run_checks(*self.ctx)
                    for j in self.svc.list_jobs(*self.ctx):
                        self.assertEqual((j["contract_id"], j["cover"]), (c["id"], "comprehensive"))
                        self.finish(j)
                        done += 1
                    self.later(days=5)
                self.assertEqual(done, visits)
                self.assertEqual(self.svc.get_contract(*self.ctx, c["id"])["plans"][0]["status"], "ended")

    def test_units_are_checked(self) -> None:
        a = self.asset()
        self.contract([a])
        with self.assertRaisesRegex(ValueError, "already covered"):
            self.contract([a])
        with self.assertRaisesRegex(ValueError, "belongs to"):
            self.contract([self.asset(customer_id=self.other)])

    def test_renewal(self) -> None:
        c = self.contract([self.asset()])
        self.assertFalse(c["needs_renewal"])
        self.later(days=320)
        self.assertTrue(self.svc.get_contract(*self.ctx, c["id"])["needs_renewal"])
        new = self.svc.renew_contract(*self.ctx, c["id"], {"value": 11000}, self.admin)
        self.assertEqual((new["start_on"], new["value"], new["state"], len(new["assets"])), (worktime.add_days(c["end_on"], 1), 11000.0, "draft", 1))
        self.assertFalse(self.svc.get_contract(*self.ctx, c["id"])["needs_renewal"])
        self.assertEqual(self.svc.activate_contract(*self.ctx, new["id"], self.admin)["state"], "upcoming")

    def test_cancelling_stops_visits_and_bills(self) -> None:
        a = self.asset()
        c = self.contract([a], visits_per_year=12, bill_months=1)
        self.later(days=10)
        self.svc.run_checks(*self.ctx)
        self.assertEqual(len(self.svc.list_jobs(*self.ctx)), 1)
        c = self.svc.cancel_contract(*self.ctx, c["id"], {"reason": "Moved away"}, self.admin)
        self.assertEqual({b["status"] for b in c["bills"]}, {"cancelled"})
        self.later(days=60)
        self.svc.run_checks(*self.ctx)
        self.assertEqual(self.svc.list_jobs(*self.ctx), [])
        self.assertEqual(self.svc.get_asset(*self.ctx, a["id"])["cover"]["kind"], "none")


class TestPlans(SupportCase):
    def plan(self, asset, **kw):
        return self.svc.create_plan(*self.ctx, {"name": "Service", "asset_id": asset["id"], **kw}, self.admin)

    def test_job_opens_ahead_and_the_next_counts_from_completion(self) -> None:
        self.plan(self.machine(), every_n=1, every_unit="months", next_due_on=self.day(10), lead_days=3, checklist="Oil level\nBelt")
        self.assertEqual(self.svc.list_jobs(*self.ctx), [])
        self.later(days=7)
        self.svc.run_checks(*self.ctx)
        self.svc.run_checks(*self.ctx)
        (job,) = self.svc.list_jobs(*self.ctx)
        with self.assertRaisesRegex(ValueError, "Oil level"):
            self.finish(job)
        self.later(days=8)
        self.finish(job, checklist=[{"result": "ok"}, {"result": "not_ok", "note": "Worn"}])
        self.assertEqual(self.svc.list_plans(*self.ctx)[0]["next_due_on"], worktime.add_months(self.svc.today(), 1))

    def test_fixed_dates_do_not_drift(self) -> None:
        self.plan(self.machine(), every_n=7, every_unit="days", basis="fixed", next_due_on=self.day(0), lead_days=0)
        start = self.svc.today()
        self.later(days=16)
        self.finish(self.svc.list_jobs(*self.ctx)[0])
        self.assertEqual(self.svc.list_plans(*self.ctx)[0]["next_due_on"], worktime.add_days(start, 21))

    def test_hours_run_make_a_service_due(self) -> None:
        a = self.svc.create_point(*self.ctx, self.machine()["id"], {"name": "Hours", "unit": "h", "kind": "meter"}, self.admin)
        point = a["points"][0]["id"]
        self.svc.add_reading(*self.ctx, point, {"value": 1000}, self.tech)
        self.plan(a, point_id=point, every_reading=250, lead_days=3)
        self.later(days=10)
        self.assertEqual(self.svc.add_reading(*self.ctx, point, {"value": 1100}, self.tech)["jobs"], [])
        self.assertEqual(self.svc.list_plans(*self.ctx)[0]["due_on"], self.day(15))
        self.later(days=13)
        self.assertEqual(len(self.svc.add_reading(*self.ctx, point, {"value": 1230}, self.tech)["jobs"]), 1)
        self.later(days=2)
        self.svc.add_reading(*self.ctx, point, {"value": 1260}, self.tech)
        (job,) = self.svc.list_jobs(*self.ctx)
        self.finish(job)
        self.assertEqual(self.svc.list_plans(*self.ctx)[0]["next_due_reading"], 1510.0)

    def test_time_alone_brings_a_meter_service_due(self) -> None:
        a = self.svc.create_point(*self.ctx, self.machine()["id"], {"name": "Hours", "unit": "h", "kind": "meter"}, self.admin)
        point = a["points"][0]["id"]
        self.svc.add_reading(*self.ctx, point, {"value": 1000}, self.tech)
        self.plan(a, point_id=point, every_reading=250, lead_days=3)
        self.later(days=10)
        self.svc.add_reading(*self.ctx, point, {"value": 1100}, self.tech)
        self.later(days=13)  # nobody typed a reading, but at 10 hours a day it is 2 days away
        self.assertEqual(self.svc.run_checks(*self.ctx)["jobs_opened"], 1)


class TestJobs(SupportCase):
    def test_parts_move_stock_and_ledger(self) -> None:
        before = self.gl("1200")
        job = self.job(asset_id=self.machine()["id"])
        job = self.svc.issue_part(*self.ctx, job["id"], {"item_id": self.seal, "qty": 3}, self.admin)
        self.assertEqual((job["parts_cost"], self.gl("6610"), self.gl("1200") - before), (300.0, 300.0, -300.0))
        job = self.svc.return_part(*self.ctx, job["parts"][0]["id"], {"qty": 1}, self.admin)
        self.assertEqual((job["parts_cost"], self.gl("6610")), (200.0, 200.0))
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.seal, self.main)["on_hand"], 48)
        with self.assertRaisesRegex(ValueError, "Only 2"):
            self.svc.return_part(*self.ctx, job["parts"][0]["id"], {"qty": 3}, self.admin)
        with self.assertRaisesRegex(ValueError, "Only 48"):
            self.svc.issue_part(*self.ctx, job["id"], {"item_id": self.seal, "qty": 500}, self.admin)
        with self.assertRaisesRegex(ValueError, "Return the spare parts"):
            self.svc.cancel_job(*self.ctx, job["id"], {"reason": "x"}, self.admin)

    def test_batch_is_chosen_when_none_is_given(self) -> None:
        oil = self.inv.create_item(*self.ctx, "OIL", "Oil", standard_cost=10, track_batch=True)["id"]
        for batch, qty in (("B1", 2), ("B2", 9)):
            self.inv.record_stock_movement(*self.ctx, oil, self.main, qty, unit_cost=10, movement_type="opening", batch_no=batch)
        job = self.svc.issue_part(*self.ctx, self.job(asset_id=self.machine()["id"])["id"], {"item_id": oil, "qty": 5}, self.admin)
        self.assertEqual(job["parts"][0]["batch_no"], "B2")

    def field_job(self, asset):
        job = self.job(asset_id=asset["id"], assigned_to=self.tech)
        self.svc.start_travel(*self.ctx, job["id"], {}, self.tech)
        self.later(minutes=30)
        self.svc.check_in(*self.ctx, job["id"], {"latitude": 18.52, "longitude": 73.85}, self.tech)
        self.svc.issue_part(*self.ctx, job["id"], {"item_id": self.seal, "qty": 2}, self.tech)
        self.later(minutes=90)
        return self.svc.complete_job(*self.ctx, job["id"], {"work_done": "Seal changed", "signed_by": "Asha", "signature": PNG}, self.tech)

    def test_chargeable_job_is_billed(self) -> None:
        job = self.field_job(self.asset())
        self.assertEqual((job["labour_minutes"], job["labour_cost"], job["charges"]), (90, 450.0, {"labour": 900.0, "visit": 500.0, "parts": 360.0}))
        self.assertEqual(self.svc.get_signature(*self.ctx, job["id"])["image"], PNG)
        job = self.svc.close_job(*self.ctx, job["id"], {"bill": True, "visit": 0}, self.admin)
        inv = self.fin.get_ar_invoice(self.tid, job["invoice_id"])
        self.assertEqual((float(inv["subtotal"]), float(inv["igst_total"])), (1260.0, 226.8))
        self.assertEqual((self.gl("4100"), self.gl("4000"), self.gl("5410")), (900.0, 360.0, 200.0))

    def test_cover_decides_what_is_free(self) -> None:
        a = self.asset()
        self.contract([a], coverage="labour_only")
        job = self.field_job(a)
        self.assertEqual((job["cover"], job["charges"]), ("labour_only", {"labour": 0.0, "visit": 0.0, "parts": 360.0}))
        job = self.field_job(self.asset(warranty_start=self.day(-10), warranty_end=self.day(10)))
        self.assertEqual(job["charges"], {"labour": 0.0, "visit": 0.0, "parts": 0.0})
        with self.assertRaisesRegex(ValueError, "nothing to bill"):
            self.svc.close_job(*self.ctx, job["id"], {"bill": True}, self.admin)

    def test_signature_or_reason_is_needed_for_a_customer(self) -> None:
        job = self.job(asset_id=self.asset()["id"])
        with self.assertRaisesRegex(ValueError, "sign"):
            self.svc.complete_job(*self.ctx, job["id"], {"work_done": "x"}, self.admin)
        with self.assertRaisesRegex(ValueError, "signature must be"):
            self.finish(job, signature="data:image/png;base64,PHN2Zz4=")
        done = self.svc.complete_job(*self.ctx, job["id"], {"work_done": "x", "unsigned_reason": "Nobody on site"}, self.admin)
        self.assertEqual(done["status"], "completed")

    def test_ticket_follows_its_job(self) -> None:
        t = self.ticket(asset_id=self.asset()["id"])
        job = self.job(ticket_id=t["id"])
        self.assertEqual(self.svc.get_ticket(*self.ctx, t["id"])["status"], "in_progress")
        with self.assertRaisesRegex(ValueError, "Finish or cancel"):
            self.svc.resolve_ticket(*self.ctx, t["id"], {"resolution": "x"}, self.agent)
        self.finish(job, work_done="New seal")
        t = self.svc.get_ticket(*self.ctx, t["id"])
        self.assertEqual((t["status"], t["resolution"]), ("resolved", "New seal"))

    @unittest.skipUnless(__import__("importlib.util").util.find_spec("packages.modules.manufacturing"), "Manufacturing is not installed")
    def test_stopped_machine_reaches_the_shop_floor(self) -> None:
        mfg = self.app.services["manufacturing"]
        wc = mfg.create_work_center(*self.ctx, {"code": "WC", "name": "Shop"}, self.admin)["id"]
        machine = mfg.create_machine(*self.ctx, {"work_center_id": wc, "code": "M1", "name": "Press"}, self.admin)["id"]
        self.assertEqual([self.svc.import_machines(*self.ctx, {}, self.admin)["added"] for _ in range(2)], [1, 0])
        asset = self.svc.list_assets(*self.ctx, "plant")[0]

        def state() -> str:
            return next(m["status"] for m in mfg.kiosk_options(*self.ctx)["machines"] if m["id"] == machine)

        first, second = self.job(asset_id=asset["id"], is_stopped=True), self.job(asset_id=asset["id"], is_stopped=True)
        self.assertEqual(state(), "down")
        self.later(minutes=45)
        self.assertEqual(self.finish(first)["downtime_minutes"], 45)
        self.assertEqual((self.svc.get_asset(*self.ctx, asset["id"])["status"], state()), ("down", "down"))
        self.finish(second)
        self.assertEqual((self.svc.get_asset(*self.ctx, asset["id"])["status"], state()), ("in_service", "available"))

    def test_works_without_sales_and_manufacturing(self) -> None:
        for name in ("sales", "manufacturing"):
            self.app.services.pop(name, None)
        job = self.job(asset_id=self.machine()["id"], is_stopped=True)
        self.finish(self.svc.issue_part(*self.ctx, job["id"], {"item_id": self.seal, "qty": 1}, self.admin))
        self.svc.close_job(*self.ctx, job["id"], {}, self.admin)
        self.svc.create_ticket(*self.ctx, {"customer_name": "Walk-in", "subject": "Help"}, self.agent)
        for fn in (self.svc.options, self.svc.summary, self.svc.reports, self.svc.list_plans, self.svc.dispatch_board):
            fn(*self.ctx)

    def test_failure_leaves_nothing_behind(self) -> None:
        job = self.job(asset_id=self.machine()["id"])
        with mock.patch.object(self.fin, "post_journal_entry", side_effect=ValueError("period locked")):
            with self.assertRaises(ValueError):
                self.svc.issue_part(*self.ctx, job["id"], {"item_id": self.seal, "qty": 3}, self.admin)
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.seal, self.main)["on_hand"], 50)


class TestAccess(SupportCase):
    def test_technician_works_own_jobs_without_seeing_costs(self) -> None:
        mine, other = (self.job(asset_id=self.asset()["id"], assigned_to=user) for user in (self.tech, self.admin))
        self.svc.issue_part(*self.ctx, mine["id"], {"item_id": self.seal, "qty": 1}, self.admin)
        self.assertEqual(self.request(self.tech, "POST", f"/jobs/{other['id']}/check-in", {})[0], 403)
        status, job = self.request(self.tech, "POST", f"/jobs/{mine['id']}/check-in", {})
        self.assertEqual((status, job["status"]), (200, "working"))
        self.assertNotIn("parts_cost", job)
        self.assertNotIn("unit_cost", job["parts"][0])
        self.assertIn("unit_cost", self.request(self.admin, "GET", f"/jobs/{mine['id']}")[1]["parts"][0])
        self.assertEqual(self.request(self.tech, "POST", "/contracts", {})[0], 403)
        self.assertEqual(self.request(self.agent, "POST", f"/jobs/{mine['id']}/close", {})[0], 403)

    def test_every_list_answers(self) -> None:
        self.contract([self.asset()], visits_per_year=4)
        self.ticket()
        for path in ("options", "summary", "reports", "settings", "tickets", "tickets?scope=all", "articles", "articles?q=pump", "assets", "lookup?q=pump", "contracts", "plans", "jobs?scope=done", "my-jobs", "board"):
            with self.subTest(path=path):
                self.assertEqual(self.request(self.admin, "GET", f"/{path}")[0], 200)

    def test_bad_input_is_explained(self) -> None:
        for path in ("tickets", "assets", "contracts", "plans", "jobs", "intake", "policies", "articles", "warranty-terms"):
            with self.subTest(path=path):
                self.assertEqual(self.request(self.admin, "POST", f"/{path}", {})[0], 400)


class TestSampleData(SupportCase):
    def test_a_year_of_service_that_ends_today(self):
        load_sample_data(self.svc, *self.ctx, self.admin)
        today = self.svc.summary(*self.ctx)
        self.assertEqual([len(today[k]) for k in ("stopped", "late_tickets", "to_close", "renewals", "bills_due")], [1] * 5)
        jobs = self.svc.list_jobs(*self.ctx, "all")
        self.assertIn("predictive", {j["kind"] for j in jobs})
        for j in jobs:
            self.assertLessEqual(j["created_at"], j["completed_at"] or self.svc.now())
            self.assertGreaterEqual(j["downtime_minutes"], 0)
        accounts = self.fin.trial_balance(*self.ctx)["accounts"]
        self.assertAlmostEqual(sum(a["debit"] - a["credit"] for a in accounts), 0, 2)
        with self.assertRaisesRegex(ValueError, "already loaded"):
            load_sample_data(self.svc, *self.ctx, self.admin)

    def test_it_loads_on_every_day_of_the_week(self):
        for n in range(1, 7):
            with self.subTest(days_later=n):
                self.tearDown()
                self.setUp()
                self.later(days=n)
                load_sample_data(self.svc, *self.ctx, self.admin)
                self.assertEqual(len(self.svc.summary(*self.ctx)["stopped"]), 1)


if __name__ == "__main__":
    unittest.main()
