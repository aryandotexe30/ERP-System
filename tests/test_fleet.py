from __future__ import annotations

import base64
import datetime as dt
import json
import os
import tempfile
import unittest

from apps.api.app import ERPApplication
from packages.contracts import events_schema
from packages.core.config import AppConfig
from packages.modules.fleet.common import IST, today
from packages.modules.fleet.demo import load_sample_data


def day(offset: int = 0) -> str:
    return (dt.date.fromisoformat(today()) + dt.timedelta(days=offset)).isoformat()


def hours(offset: float) -> str:
    return (dt.datetime.now(IST) + dt.timedelta(hours=offset)).replace(microsecond=0).isoformat()


class FleetCase(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.app = ERPApplication(AppConfig.from_env(db_path=os.environ.get("FLEET_TEST_DB", ":memory:"), storage_dir=self.dir.name))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.ctx = (self.tid, self.cid)
        s = self.app.services
        self.svc, self.fin, self.inv, self.proc, self.sales = (s[k] for k in ("fleet", "finance", "inventory", "procurement", "sales"))
        self.user = self.app.auth.create_user(self.tid, "fleet@x.in", "Manager", "Password1", ["Admin"])["id"]
        self.driver = self.svc.create_driver(*self.ctx, {"name": "Suresh", "phone": "98220 14567", "licence_expires": day(300)}, self.user)["id"]
        self.other = self.svc.create_driver(*self.ctx, {"name": "Imran", "phone": "9890123478"}, self.user)["id"]
        self.vehicle = self.svc.create_vehicle(*self.ctx, {
            "reg_no": "mh 12-ab 1234", "kind": "truck", "fuel_type": "diesel", "capacity_kg": 1000, "tank_size": 60, "odometer": 50000, "odometer_on": day(-30), "driver_id": self.driver}, self.user)["id"]

    def tearDown(self) -> None:
        self.app.db.close()
        self.dir.cleanup()

    def trip(self, **kw):
        return self.svc.create_trip(*self.ctx, {"vehicle_id": self.vehicle, "origin": "Pune", "destination": "Nashik", "planned_start": hours(-5), "planned_end": hours(5), **kw}, self.user)

    def start(self, trip, odometer=50000, **kw):
        override = kw.pop("may_override", False)
        return self.svc.start_trip(*self.ctx, trip["id"], {"start_odometer": odometer, "at": hours(-4), **kw}, self.user, may_override=override)

    def finish(self, trip, odometer=50400, **kw):
        return self.svc.finish_trip(*self.ctx, trip["id"], {"end_odometer": odometer, **kw}, self.user)

    def spend(self, **kw):
        return self.svc.add_expense(*self.ctx, {"kind": "toll", "amount": 100, "paid_from": "cash", "vehicle_id": self.vehicle, **kw}, self.user)

    def fuel(self, odometer, quantity=40, ago=0, **kw):
        return self.svc.add_fuel(*self.ctx, {"vehicle_id": self.vehicle, "odometer": odometer, "quantity": quantity, "rate": 90, "paid_from": "bank", "filled_on": day(-ago), **kw}, self.user)

    def money(self, kind, amount, driver=None, **kw):
        return self.svc.driver_money(*self.ctx, driver or self.driver, {"kind": kind, "amount": amount, **kw}, self.user)

    def gl(self, code):
        return self.fin.get_account_balance(*self.ctx, code)["balance"]

    def odometer(self):
        return self.svc._vehicle(*self.ctx, self.vehicle)["odometer"]


class TestVehiclesAndPapers(FleetCase):
    def test_registration_is_cleaned_and_unique(self):
        self.assertEqual("MH12AB1234", self.svc._vehicle(*self.ctx, self.vehicle)["reg_no"])
        with self.assertRaisesRegex(ValueError, "already in your list"):
            self.svc.create_vehicle(*self.ctx, {"reg_no": "MH12AB1234", "kind": "car", "fuel_type": "petrol"}, self.user)
        with self.assertRaisesRegex(ValueError, "should look like"):
            self.svc.create_vehicle(*self.ctx, {"reg_no": "TRUCK", "kind": "car", "fuel_type": "petrol"}, self.user)

    def test_one_usual_vehicle_per_driver_with_history(self):
        second = self.svc.create_vehicle(*self.ctx, {"reg_no": "MH12ZZ1", "kind": "van", "fuel_type": "cng", "driver_id": self.driver}, self.user)
        self.assertEqual("Suresh", second["driver_name"])
        self.assertIsNone(self.svc._vehicle(*self.ctx, self.vehicle)["driver_id"])
        history = self.svc.vehicle_file(*self.ctx, self.vehicle)["drivers"]
        self.assertEqual([day()], [h["to_date"] for h in history])

    def test_expired_paper_keeps_the_vehicle_in(self):
        self.svc.add_document(*self.ctx, "vehicle", self.vehicle, {"kind": "insurance", "expires_on": day(-2)}, self.user)
        trip = self.trip()
        self.assertEqual(1, len(self.svc.get_trip(*self.ctx, trip["id"])["blocks"]))
        with self.assertRaisesRegex(ValueError, "Insurance expired"):
            self.start(trip, override_reason="urgent")  # no right to override
        with self.assertRaisesRegex(ValueError, "Give a reason"):
            self.start(trip, may_override=True)
        out = self.start(trip, may_override=True, override_reason="Renewal paid today")
        self.assertIn("Renewal paid today", out["override_note"])

    def test_renewal_replaces_and_removal_restores(self):
        add = lambda left: self.svc.add_document(*self.ctx, "vehicle", self.vehicle, {"kind": "pollution", "expires_on": day(left)}, self.user)  # noqa: E731
        self.assertEqual("due_soon", add(5)["state"])
        newer = add(180)
        self.assertEqual("replaced", add(-200)["status"])
        self.assertEqual([newer["id"]], [d["id"] for d in self.svc.list_documents(*self.ctx, self.vehicle)])
        self.svc.remove_document(*self.ctx, newer["id"], {}, self.user)
        self.assertEqual([5], [d["days_left"] for d in self.svc.list_documents(*self.ctx, self.vehicle)])

    def test_file_is_checked_and_returned(self):
        pdf = b"%PDF-1.4 test"
        upload = {"name": "policy.pdf", "type": "application/pdf", "data": base64.b64encode(pdf).decode()}
        doc = self.svc.add_document(*self.ctx, "vehicle", self.vehicle, {"kind": "insurance", "expires_on": day(90), "file": upload}, self.user)
        self.assertEqual(pdf, base64.b64decode(self.svc.document_file(*self.ctx, doc["id"])["data"]))
        self.assertNotIn("file_key", doc)
        for bad in ({**upload, "type": "text/html"}, {**upload, "data": base64.b64encode(b"<script>").decode()}, {**upload, "data": "%%"}, "x"):
            with self.assertRaises(ValueError):
                self.svc.add_document(*self.ctx, "vehicle", self.vehicle, {"kind": "insurance", "expires_on": day(90), "file": bad}, self.user)

    def test_paper_cost_reaches_the_books(self):
        self.svc.add_document(*self.ctx, "vehicle", self.vehicle, {"kind": "insurance", "expires_on": day(365), "cost": 10000, "gst_rate": "18", "paid_from": "bank"}, self.user)
        self.assertEqual((10000, 1800, -11800), (self.gl("6360"), self.gl("1300"), self.gl("1010")))

    def test_reminders_go_out_once(self):
        sent = []
        self.app.events.subscribe(events_schema.NOTIFICATION_DISPATCH, lambda e: sent.append(e["payload"]["subject"]))
        self.svc.add_document(*self.ctx, "vehicle", self.vehicle, {"kind": "permit", "expires_on": day(3)}, self.user)
        self.assertEqual(1, self.svc.send_reminders(*self.ctx)["new_alerts"])
        self.assertEqual(0, self.svc.send_reminders(*self.ctx)["new_alerts"])
        self.assertEqual(["MH12AB1234: State permit ends in 3 days"], sent)


class TestTrips(FleetCase):
    def test_full_trip(self):
        trip = self.trip(load_kg=800, stops=[{"place": "Sinnar"}, {"place": "Nashik"}])
        self.money("advance", 1000, trip_id=trip["id"])
        self.start(trip)
        self.svc.log_route(*self.ctx, trip["id"], {"place": "Chakan", "at": hours(-3)}, self.user)
        with self.assertRaisesRegex(ValueError, "Sinnar, Nashik"):
            self.finish(trip)
        first, second = trip["stops"]
        self.svc.finish_stop(*self.ctx, first["id"], {"received_by": "Anil"}, self.user)
        with self.assertRaisesRegex(ValueError, "Write why"):
            self.svc.finish_stop(*self.ctx, second["id"], {"result": "failed"}, self.user)
        self.svc.finish_stop(*self.ctx, second["id"], {"result": "failed", "note": "Shop closed"}, self.user)
        self.spend(paid_from="driver", trip_id=trip["id"], amount=640)
        done = self.finish(trip)
        self.assertEqual((400, 640, 1.6, 360), (done["km"], done["cost"], done["cost_per_km"], done["driver_holds"]))
        self.assertEqual(["started", "passed", "stop_done", "stop_failed", "finished"], [e["kind"] for e in done["log"]])
        with self.assertRaisesRegex(ValueError, "Only ₹360"):
            self.svc.settle_trip(*self.ctx, trip["id"], {"amount": 500}, self.user)
        self.svc.settle_trip(*self.ctx, trip["id"], {"amount": 300}, self.user)
        self.assertEqual(60, self.svc._driver(*self.ctx, self.driver)["balance"])
        self.assertEqual((60, 640, -700), (self.gl("1350"), self.gl("6300"), self.gl("1000")))
        with self.assertRaisesRegex(ValueError, "already settled"):
            self.spend(paid_from="driver", trip_id=trip["id"])

    def test_trip_profit_counts_fuel_from_other_fills(self):
        self.fuel(50000, 40, ago=9)
        self.fuel(50400, 40, ago=6)  # 10 km a litre at 90
        buyer = self.sales.create_customer(*self.ctx, "C1", "Kaveri")["id"]
        trip = self.trip(customer_id=buyer, freight_amount=5000)
        self.assertIsNone(self.start(trip, 50400)["profit"])
        done = self.finish(trip, 50600)
        self.assertEqual((1800, 3200, 9), (done["fuel_estimate"], done["profit"], done["cost_per_km"]))
        self.svc.add_fuel(*self.ctx, {"trip_id": trip["id"], "odometer": 50600, "quantity": 20, "rate": 90, "paid_from": "bank"}, self.user)
        again = self.svc.get_trip(*self.ctx, trip["id"])
        self.assertEqual((0, 1800, 3200), (again["fuel_estimate"], again["cost"], again["profit"]))

    def test_no_double_booking_or_overload(self):
        self.trip()
        with self.assertRaisesRegex(ValueError, "MH12AB1234 is on TRIP"):
            self.trip(driver_id=self.other)
        second = self.svc.create_vehicle(*self.ctx, {"reg_no": "MH12ZZ1", "kind": "van", "fuel_type": "cng"}, self.user)["id"]
        with self.assertRaisesRegex(ValueError, "Suresh is on TRIP"):
            self.trip(vehicle_id=second, driver_id=self.driver)
        self.trip(vehicle_id=second, driver_id=self.other)
        self.trip(planned_start=hours(5), planned_end=hours(9))
        with self.assertRaisesRegex(ValueError, "200 kg over"):
            self.trip(planned_start=hours(20), planned_end=hours(22), load_kg=1200)

    def test_only_one_trip_on_the_road(self):
        first, second = self.trip(), self.trip(planned_start=hours(6), planned_end=hours(9))
        self.start(first)
        with self.assertRaisesRegex(ValueError, "still on another trip"):
            self.start(second)
        with self.assertRaisesRegex(ValueError, "cannot be cancelled"):
            self.svc.cancel_trip(*self.ctx, first["id"], {"reason": "x"}, self.user)
        self.finish(first)
        with self.assertRaisesRegex(ValueError, "not on the road"):
            self.finish(first)

    def test_sales_delivery_waits_for_a_vehicle(self):
        warehouse = self.inv.ensure_default_warehouses(*self.ctx)["MAIN"]["id"]
        item = self.inv.create_item(*self.ctx, "PUMP", "Pump", standard_cost=10)["id"]
        self.inv.record_stock_movement(*self.ctx, item, warehouse, 10, unit_cost=10)
        buyer = self.sales.create_customer(*self.ctx, "C1", "Kaveri")["id"]
        for carrier in ("", "BlueDart"):
            order = self.sales.create_sales_order(*self.ctx, buyer, [{"item_id": item, "description": "Pump", "qty": 2, "unit_price": 50}], warehouse_id=warehouse)
            self.sales.deliver_and_invoice(*self.ctx, order["id"], warehouse, carrier)
        waiting = self.svc.list_consignments(*self.ctx)
        self.assertEqual(["Kaveri"], [c["customer_name"] for c in waiting])
        stops = [{"place": "Nashik", "consignment_id": waiting[0]["id"]}]
        trip = self.trip(stops=stops)
        self.assertEqual("Kaveri", trip["stops"][0]["party_name"])
        with self.assertRaisesRegex(ValueError, "already on a trip"):
            self.trip(planned_start=hours(6), planned_end=hours(9), stops=stops)
        self.svc.cancel_trip(*self.ctx, trip["id"], {"reason": "Rain"}, self.user)
        self.assertEqual(1, len(self.svc.list_consignments(*self.ctx)))
        again = self.trip(stops=stops)
        self.svc.update_trip(*self.ctx, again["id"], {"goods": "Pumps", "stops": stops}, self.user)
        again = self.start(again)
        self.svc.finish_stop(*self.ctx, again["stops"][0]["id"], {"result": "failed", "note": "Closed"}, self.user)
        self.assertEqual(1, len(self.svc.list_consignments(*self.ctx)))

    def test_freight_invoice(self):
        buyer = self.sales.create_customer(*self.ctx, "C1", "Kaveri", state_code="29")["id"]
        trip = self.trip(customer_id=buyer, freight_amount=10000)
        with self.assertRaisesRegex(ValueError, "Finish the trip"):
            self.svc.bill_freight(*self.ctx, trip["id"], {}, self.user)
        self.start(trip)
        self.finish(trip)
        billed = self.svc.bill_freight(*self.ctx, trip["id"], {"gst_rate": "5"}, self.user)
        self.assertEqual((10000, 10500, 500), (self.gl("4100"), self.gl("1100"), self.gl("2130")))
        self.assertTrue(billed["invoice_no"])
        for change in ({"freight_amount": 1}, {"customer_id": None}):
            with self.assertRaisesRegex(ValueError, "billed on"):
                self.svc.update_trip(*self.ctx, trip["id"], change, self.user)
        with self.assertRaisesRegex(ValueError, "Already billed"):
            self.svc.bill_freight(*self.ctx, trip["id"], {}, self.user)

    def test_breakdown_on_the_road_opens_a_job(self):
        trip = self.trip()
        self.start(trip)
        self.svc.log_route(*self.ctx, trip["id"], {"place": "Manchar", "kind": "breakdown", "note": "Radiator leak"}, self.user)
        job = self.svc.list_jobs(*self.ctx)[0]
        self.assertEqual(("Radiator leak", trip["id"]), (job["problem"], job["trip_id"]))
        self.finish(trip)
        self.svc.finish_job(*self.ctx, job["id"], {"work_done": "New hose", "odometer": 50400, "cost": 900, "paid_from": "cash"}, self.user)
        self.assertEqual(900, self.svc.get_trip(*self.ctx, trip["id"])["cost"])

    def test_times_must_make_sense(self):
        with self.assertRaisesRegex(ValueError, "must end after"):
            self.trip(planned_end=hours(-6))
        trip = self.trip()
        with self.assertRaisesRegex(ValueError, "in the future"):
            self.start(trip, at=hours(2))
        self.start(trip)
        with self.assertRaisesRegex(ValueError, "cannot finish before"):
            self.finish(trip, at=hours(-6))
        self.svc.log_route(*self.ctx, trip["id"], {"place": "Chakan"}, self.user)
        logged = self.svc.get_trip(*self.ctx, trip["id"])["log"][-1]["happened_at"]
        self.assertEqual(logged, self.finish(trip, at=logged[:17] + "00+00:00")["ended_at"])


class TestOdometerAndFuel(FleetCase):
    def test_readings_only_go_up(self):
        self.fuel(50000, ago=3)
        with self.assertRaisesRegex(ValueError, "already read 50,000"):
            self.fuel(49000, ago=1)
        with self.assertRaisesRegex(ValueError, "save again to confirm"):
            self.fuel(58000)
        self.fuel(58000, confirm_odometer=True)
        self.assertEqual(58000, self.odometer())

    def test_refused_fill_leaves_nothing(self):
        with self.assertRaises(ValueError):
            self.fuel(90000)
        with self.assertRaisesRegex(ValueError, "more than the 60 L tank"):
            self.fuel(50100, quantity=80)
        self.assertEqual([], self.svc.list_expenses(*self.ctx))
        self.assertEqual(0, self.gl("6300"))

    def test_mileage_between_full_tanks(self):
        self.fuel(50000, 40, ago=9)
        self.fuel(50200, 20, ago=6, full_tank=False)
        self.fuel(50480, 28, ago=4)
        self.fuel(50780, 50, ago=2)
        newest = self.svc.list_fuel(*self.ctx)
        self.assertEqual([6.0, 10.0, None, None], [f["mileage"] for f in newest])
        self.svc.update_vehicle(*self.ctx, self.vehicle, {"expected_mileage": 10}, self.user)
        self.assertEqual([True, False, False, False], [f["low"] for f in self.svc.list_fuel(*self.ctx)])
        self.assertTrue(any(a["kind"] == "mileage" for a in self.svc.alerts(*self.ctx)))

    def test_taking_back_a_fill(self):
        fill = self.fuel(50500)
        self.svc.void_expense(*self.ctx, fill["expense_id"], {"reason": "Wrong vehicle"}, self.user)
        self.assertEqual((50000, 0, 0), (self.odometer(), self.gl("6300"), self.gl("1010")))
        self.assertEqual([], self.svc.list_fuel(*self.ctx))
        with self.assertRaisesRegex(ValueError, "already taken back"):
            self.svc.void_expense(*self.ctx, fill["expense_id"], {"reason": "again"}, self.user)

    def test_new_meter_does_not_change_distance(self):
        self.fuel(50400, ago=2)
        self.svc.add_plan(*self.ctx, {"vehicle_id": self.vehicle, "task": "Oil", "every_km": 1000, "last_done_km": 50000}, self.user)
        self.svc.correct_odometer(*self.ctx, self.vehicle, {"odometer": 0, "reason": "New meter"}, self.user)
        self.fuel(100)
        self.assertEqual(500, self.svc.list_plans(*self.ctx)[0]["km_left"])
        self.assertEqual(100, self.svc.report(*self.ctx, day(-1), day())["vehicles"][0]["km"])
        self.assertEqual([None, None], [f["mileage"] for f in self.svc.list_fuel(*self.ctx)])


class TestMoney(FleetCase):
    def test_every_way_of_paying(self):
        self.svc.recharge_fastag(*self.ctx, {"amount": 1000, "via": "bank"}, self.user)
        self.spend(paid_from="fastag", amount=250)
        self.assertEqual((750, 750), (self.svc.fastag(*self.ctx)["balance"], self.gl("1360")))
        vendor = self.proc.create_vendor(*self.ctx, "V1", "Shree Motors")["id"]
        bill = self.spend(kind="repair", paid_from="supplier", vendor_id=vendor, amount=2000, gst_rate="18")
        self.assertEqual((2000, 360, 2360), (self.gl("6350"), self.gl("1300"), self.gl("2000")))
        self.assertEqual("Shree Motors", self.fin.get_ap_bill(self.tid, bill["bill_id"])["vendor_name"])
        with self.assertRaisesRegex(ValueError, "credit note"):
            self.svc.void_expense(*self.ctx, bill["id"], {"reason": "x"}, self.user)
        with self.assertRaisesRegex(ValueError, "GST cannot be claimed"):
            self.spend(gst_rate="18")
        with self.assertRaisesRegex(ValueError, "FASTag pays only"):
            self.spend(kind="repair", paid_from="fastag")
        self.assertTrue(self.fin.trial_balance(*self.ctx)["balanced"])

    def test_bad_amounts(self):
        for amount in (0, -5, "abc", "nan", "inf", None, 0.001):
            with self.assertRaises(ValueError, msg=str(amount)):
                self.spend(amount=amount)

    def test_driver_account(self):
        self.money("advance", 500)
        self.spend(paid_from="driver", driver_id=self.driver, amount=700)
        with self.assertRaisesRegex(ValueError, "holds only ₹0"):
            self.money("returned", 1)
        with self.assertRaisesRegex(ValueError, "Settle ₹200"):
            self.svc.set_driver_status(*self.ctx, self.driver, {}, self.user)
        with self.assertRaisesRegex(ValueError, "only ₹200"):
            self.money("paid", 300)
        self.money("paid", 200, via="bank")
        self.assertEqual([0, -200, 500], [r["balance"] for r in self.svc.driver_account(*self.ctx, self.driver)])
        self.assertEqual(0, self.gl("1350"))
        self.assertEqual("left", self.svc.set_driver_status(*self.ctx, self.driver, {}, self.user)["state"])

    def test_event_for_each_cost(self):
        seen = []
        self.app.events.subscribe(events_schema.FLEET_EXPENSE_LOGGED, lambda e: seen.append(e["payload"]["kind"]))
        self.spend()
        self.fuel(50100)
        self.assertEqual(["toll", "fuel"], seen)


class TestMaintenance(FleetCase):
    def test_service_comes_due_and_restarts(self):
        plan = self.svc.add_plan(*self.ctx, {"vehicle_id": self.vehicle, "task": "Engine oil", "every_km": 5000, "every_days": 90, "last_done_on": day(-85), "last_done_km": 46000}, self.user)
        self.assertEqual(("due_soon", 1000, 5), (plan["state"], plan["km_left"], plan["days_left"]))
        job = self.svc.open_job(*self.ctx, {"vehicle_id": self.vehicle, "kind": "service", "problem": "Oil change", "plan_ids": [plan["id"]]}, self.user)
        with self.assertRaisesRegex(ValueError, "in the workshop"):
            self.start(self.trip())
        self.svc.finish_job(*self.ctx, job["id"], {"work_done": "Oil and filter", "odometer": 50010, "cost": 3200, "gst_rate": "18", "paid_from": "cash"}, self.user)
        self.assertEqual(("ok", 5000, 90), tuple(self.svc.list_plans(*self.ctx)[0][k] for k in ("state", "km_left", "days_left")))
        self.assertEqual(3200, self.gl("6350"))
        with self.assertRaisesRegex(ValueError, "already closed"):
            self.svc.cancel_job(*self.ctx, job["id"], {}, self.user)

    def test_plan_needs_an_interval(self):
        with self.assertRaisesRegex(ValueError, "how often"):
            self.svc.add_plan(*self.ctx, {"vehicle_id": self.vehicle, "task": "Oil"}, self.user)


class TestAccessAndReports(FleetCase):
    def call(self, user_email, method, path, body=None):
        token = self.app.auth.authenticate(self.tid, user_email, "Password1")["access_token"]
        status, _, out = self.app.handle_api(method, f"/api/v1/fleet{path}", {}, {"Authorization": f"Bearer {token}"}, body)
        return status, json.loads(out)

    def test_driver_sees_only_own_trips(self):
        self.svc.setup(*self.ctx)
        self.assertEqual([], self.svc.setup(*self.ctx)["roles_created"])
        login = self.app.auth.create_user(self.tid, "driver@x.in", "Suresh", "Password1", ["Driver"])["id"]
        self.assertEqual(403, self.call("driver@x.in", "GET", "/my/trips")[0])
        self.svc.update_driver(*self.ctx, self.driver, {"user_id": login}, self.user)
        buyer = self.sales.create_customer(*self.ctx, "C1", "Kaveri")["id"]
        mine = self.trip(customer_id=buyer, freight_amount=9000, stops=[{"place": "Nashik"}])
        second = self.svc.create_vehicle(*self.ctx, {"reg_no": "MH12ZZ1", "kind": "van", "fuel_type": "cng"}, self.user)["id"]
        theirs = self.trip(vehicle_id=second, driver_id=self.other, stops=[{"place": "Satara"}])
        status, out = self.call("driver@x.in", "GET", "/my/trips")
        self.assertEqual((200, [mine["id"]]), (status, [t["id"] for t in out["trips"]]))
        self.assertNotIn("9000", json.dumps(out))
        for path in ("/overview", "/trips", "/expenses", "/options", f"/trips/{mine['id']}"):
            self.assertEqual(403, self.call("driver@x.in", "GET", path)[0], path)
        self.assertEqual(404, self.call("driver@x.in", "POST", f"/my/trips/{theirs['id']}/start", {"start_odometer": 1})[0])
        self.assertEqual(200, self.call("driver@x.in", "POST", f"/my/trips/{mine['id']}/start", {"start_odometer": 50000})[0])
        self.assertEqual(404, self.call("driver@x.in", "POST", f"/my/stops/{theirs['stops'][0]['id']}/result", {})[0])
        self.assertEqual(200, self.call("driver@x.in", "POST", f"/my/trips/{mine['id']}/expense", {"kind": "toll", "amount": 90, "paid_from": "bank"})[0])
        self.assertEqual((0, -90), (self.gl("1010"), self.gl("1350")))
        self.assertEqual(200, self.call("driver@x.in", "POST", f"/my/stops/{mine['stops'][0]['id']}/result", {"received_by": "Anil"})[0])
        self.assertEqual(200, self.call("driver@x.in", "POST", f"/my/trips/{mine['id']}/finish", {"end_odometer": 50210})[0])

    def test_viewer_cannot_write_or_read_forms(self):
        self.app.auth.create_user(self.tid, "view@x.in", "Viewer", "Password1", ["Viewer"])
        self.assertEqual(200, self.call("view@x.in", "GET", "/overview")[0])
        self.assertEqual(403, self.call("view@x.in", "POST", "/vehicles", {})[0])
        self.assertEqual((400, "Please fill in: registration number, type, fuel"), (lambda r: (r[0], r[1]["error"]))(self.call("fleet@x.in", "POST", "/vehicles", {})))

    def test_other_tenant_and_company_see_nothing(self):
        for ctx in (("other", self.cid), (self.tid, "other")):
            with self.assertRaises(KeyError):
                self.svc.update_vehicle(*ctx, self.vehicle, {}, self.user)
            self.assertEqual([], self.svc.list_vehicles(*ctx))

    def test_report_counts_the_period(self):
        self.spend(amount=300, spent_on=day(-40))
        self.spend(amount=200)
        trip = self.trip()
        self.start(trip)
        self.finish(trip)
        report = self.svc.report(*self.ctx, day(-1), day())
        self.assertEqual((200, 400, 0.5, 1), tuple(report["totals"][k] for k in ("cost", "km", "cost_per_km", "trips")))
        self.assertEqual(100, report["drivers"][0]["on_time_pct"])

    def test_sample_data(self):
        load_sample_data(self.svc, *self.ctx, self.user)
        self.assertTrue(self.fin.trial_balance(*self.ctx)["balanced"])
        self.assertEqual(self.gl("1360"), self.svc.fastag(*self.ctx)["balance"])
        self.assertAlmostEqual(self.gl("1350"), float(sum(self.svc.driver_balances(*self.ctx).values())), places=2)
        self.assertEqual(sorted(["on_road", "available", "available", "available", "in_workshop"]), sorted(v["state"] for v in self.svc.list_vehicles(*self.ctx)))
        with self.assertRaisesRegex(ValueError, "already loaded"):
            load_sample_data(self.svc, *self.ctx, self.user)


if __name__ == "__main__":
    unittest.main()
