from __future__ import annotations

import datetime as dt
import unittest

from apps.api.app import ERPApplication
from packages.contracts import events_schema
from packages.core.config import AppConfig


class QualityCase(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.ctx = (self.tid, self.cid)
        s = self.app.services
        self.svc, self.inv, self.fin, self.proc, self.sales = (s[k] for k in ("qms", "inventory", "finance", "procurement", "sales"))
        self.user = self.app.auth.create_user(self.tid, "qc@x.in", "Inspector", "Password1", ["Admin"])["id"]
        warehouses = self.inv.ensure_default_warehouses(*self.ctx)
        self.main, self.quar = warehouses["MAIN"]["id"], warehouses["QUAR"]["id"]
        self.item = self.inv.create_item(*self.ctx, "ROD", "Rod", standard_cost=10)["id"]
        self.lot = self.inv.create_item(*self.ctx, "RESIN", "Resin", standard_cost=10, track_batch=True)["id"]
        self.vendor = self.proc.create_vendor(*self.ctx, "V1", "Vendor One")["id"]
        self.events = []
        for name in (events_schema.QMS_INSPECTION_PASSED, events_schema.QMS_INSPECTION_FAILED):
            self.app.events.subscribe(name, lambda e: self.events.append((e["event"].rsplit(".", 1)[1], e["payload"])))

    def tearDown(self) -> None:
        self.app.db.close()

    def template(self, gate="incoming", code="T1", checks=None, **kw):
        checks = checks or [{"name": "Diameter", "kind": "numeric", "min_value": 9.9, "max_value": 10.1, "is_critical": True}, {"name": "Finish"}]
        return self.svc.create_template(*self.ctx, {"code": code, "name": code, "gate": gate, "checks": checks, **kw}, self.user)

    def receive(self, item, qty=100, batch=None, cost=10, **kw):
        po = self.proc.create_po(*self.ctx, self.vendor, [{"item_id": item, "qty": qty, "unit_cost": cost}], approval_threshold=9999999)
        grn = self.proc.receive_grn(*self.ctx, po["id"], self.main, [{"item_id": item, "qty_received": qty, "batch_no": batch}], **kw)
        rows = self.svc._rows("qms_inspections", self.tid, ref_id=grn["id"])
        return self.svc.get_inspection(*self.ctx, rows[0]["id"]) if rows else None

    def results(self, insp, *values):
        return [{"id": c["id"], ("readings" if c["kind"] == "numeric" else "result"): v} for c, v in zip(insp["checks"], values)]

    def decide(self, insp, *values, **kw):
        return self.svc.decide_inspection(*self.ctx, insp["id"], {"checks": self.results(insp, *values), **kw}, self.user)

    def settle(self, ncr_id, disposition, note="because"):
        return self.svc.decide_ncr(*self.ctx, ncr_id, {"disposition": disposition, "note": note}, self.user)

    def stock(self, warehouse, item=None):
        return self.inv.get_stock_balance(*self.ctx, item or self.item, warehouse, include_quarantine=True)["on_hand"]

    def gl(self, code):
        return self.fin.get_account_balance(*self.ctx, code)["balance"]

    def assert_books_match(self):
        value = sum(float(r["total_value"]) for r in self.app.db.fetchall("SELECT total_value FROM inv_stock_ledger"))
        self.assertAlmostEqual(value, self.gl("1200"), places=2)


class TestTemplates(QualityCase):
    def test_most_specific_template_wins(self) -> None:
        self.template(code="ANY")
        self.template(code="CAT", category="General")
        self.assertEqual(self.receive(self.item)["template_name"], "CAT")
        mine = self.template(code="ITEM", item_id=self.item)
        self.assertEqual(self.receive(self.item)["template_name"], "ITEM")
        self.svc.set_template_status(*self.ctx, mine["id"], {"status": "retired"}, self.user)
        self.assertEqual(self.receive(self.item)["template_name"], "CAT")

    def test_editing_leaves_open_inspections_alone(self) -> None:
        t = self.template()
        insp = self.receive(self.item)
        new = self.svc.update_template(*self.ctx, t["id"], {"name": "T1", "gate": "incoming", "checks": [{"name": "Only one"}]}, self.user)
        self.assertEqual((new["version"], len(new["checks"])), (2, 1))
        self.assertEqual(len(self.svc.get_inspection(*self.ctx, insp["id"])["checks"]), 2)

    def test_bad_limits_are_refused(self) -> None:
        for check, message in (
            ({"name": "A", "kind": "numeric"}, "minimum"),
            ({"name": "A", "kind": "numeric", "min_value": 5, "max_value": 1}, "above"),
            ({"name": "A", "kind": "numeric", "min_value": 1, "max_value": 5, "target": 9}, "outside"),
            ({"name": "A", "kind": "numeric", "min_value": "nan"}, "number"),
        ):
            with self.assertRaisesRegex(ValueError, message):
                self.template(checks=[check])

    def test_sample_size(self) -> None:
        self.template(sample_method="percent", sample_value=7)
        self.assertEqual(self.receive(self.item, 30)["sample_qty"], 3.0)


class TestIncoming(QualityCase):
    def test_stock_is_held_until_it_passes(self) -> None:
        self.template()
        insp = self.receive(self.item)
        self.assertEqual((self.stock(self.main), self.stock(self.quar), insp["held_qty"]), (0, 100, 100))
        done = self.decide(insp, "10, 10.1", "pass")
        self.assertEqual((done["status"], self.stock(self.main), self.stock(self.quar)), ("passed", 100, 0))
        self.assertEqual((self.events[0][0], self.events[0][1]["ref_type"]), ("passed", "grn"))
        with self.assertRaisesRegex(ValueError, "already passed"):
            self.decide(insp, "10", "pass")
        self.assert_books_match()

    def test_nothing_happens_without_a_template_or_hold(self) -> None:
        self.assertIsNone(self.receive(self.item))
        self.assertEqual(self.stock(self.main), 100)
        held = self.receive(self.item, qc_hold=True)
        self.assertEqual((held["checks"], self.stock(self.quar)), ([], 100))
        with self.assertRaisesRegex(ValueError, "how many"):
            self.decide(held)
        self.assertEqual(self.decide(held, qty_accepted=100)["status"], "passed")

    def test_partial_acceptance_and_return_to_vendor(self) -> None:
        self.template()
        insp = self.receive(self.item)
        with self.assertRaisesRegex(ValueError, "critical"):
            self.decide(insp, "12", "pass", qty_accepted=100)
        done = self.decide(insp, "10, 12", "pass", qty_accepted=90)
        self.assertEqual((done["status"], self.stock(self.main), self.stock(self.quar)), ("partial", 90, 10))
        ncr = done["ncrs"][0]
        self.assertEqual((ncr["qty"], ncr["held_qty"], ncr["severity"], ncr["defect"]), (10, 10, "critical", "Diameter"))
        payable = self.gl("2000")
        settled = self.settle(ncr["id"], "return_to_vendor")
        self.assertEqual((settled["status"], self.stock(self.quar), abs(self.gl("2000") - payable)), ("closed", 0, 100))
        self.assert_books_match()

    def test_return_claims_the_purchase_price_not_the_average_cost(self) -> None:
        self.receive(self.item, cost=20)
        self.template()
        insp = self.receive(self.item, cost=10)  # held at the blended 15
        ncr = self.decide(insp, "12", "pass")["ncrs"][0]
        payable = self.gl("2000")
        settled = self.settle(ncr["id"], "return_to_vendor")
        self.assertEqual((abs(self.gl("2000") - payable), settled["loss_value"], self.gl("5100")), (1000, 500, 500))
        self.assert_books_match()

    def test_scrap_books_the_loss(self) -> None:
        self.template()
        ncr = self.decide(self.receive(self.item), "12", "pass")["ncrs"][0]
        self.assertEqual(self.settle(ncr["id"], "scrap")["loss_value"], 1000)
        self.assertEqual(self.gl("5100"), 1000)
        with self.assertRaisesRegex(ValueError, "already closed"):
            self.settle(ncr["id"], "scrap")
        self.assert_books_match()

    def test_failed_batch_is_blocked_but_a_partly_good_one_is_not(self) -> None:
        self.template()
        status = lambda b: self.app.db.fetchone("SELECT status FROM inv_batches WHERE batch_no = ?", (b,))["status"]  # noqa: E731
        self.decide(self.receive(self.lot, batch="B1"), "10, 12", "pass", qty_accepted=60)
        self.assertEqual(status("B1"), "active")
        ncr = self.decide(self.receive(self.lot, batch="B2"), "12", "pass")["ncrs"][0]
        self.assertEqual((status("B2"), ncr["batch_blocked"]), ("quarantined", 1))
        self.settle(ncr["id"], "use_as_is")
        self.assertEqual((status("B2"), self.stock(self.main, self.lot)), ("active", 160))
        self.assert_books_match()

    def test_qc_hold_on_the_receipt_is_held_once_and_released_by_the_inspection(self) -> None:
        self.template()
        state = lambda b: self.app.db.fetchone("SELECT status FROM inv_batches WHERE batch_no = ?", (b,))["status"]  # noqa: E731
        both = lambda: (self.stock(self.main, self.lot), self.stock(self.quar, self.lot))  # noqa: E731
        insp = self.receive(self.lot, batch="B1", qc_hold=True)
        self.assertEqual((both(), insp["held_qty"], state("B1")), ((0, 100), 100, "quarantined"))
        self.decide(insp, "10", "pass")
        self.assertEqual((both(), state("B1")), ((100, 0), "active"))
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.lot, self.main)["available"], 100)
        self.decide(self.receive(self.lot, batch="B2", qc_hold=True), "10, 12", "pass", qty_accepted=60)
        self.assertEqual((both(), state("B2")), ((160, 40), "active"))
        waived = self.receive(self.lot, batch="B3", qc_hold=True)
        self.svc.waive_inspection(*self.ctx, waived["id"], {"reason": "Urgent"}, self.user)
        self.assertEqual((both(), state("B3")), ((260, 40), "active"))
        ncr = self.decide(self.receive(self.lot, batch="B4", qc_hold=True), "12", "pass")["ncrs"][0]
        self.assertEqual((both(), state("B4")), ((260, 140), "quarantined"))
        self.settle(ncr["id"], "use_as_is")
        self.assertEqual((both(), state("B4")), ((360, 40), "active"))
        self.assert_books_match()

    def test_accepted_stock_can_go_to_another_warehouse(self) -> None:
        self.template()
        second = self.inv.create_warehouse(*self.ctx, "W2", "Second store")["id"]
        insp = self.receive(self.item, qc_hold=True)
        with self.assertRaisesRegex(ValueError, "not quarantine"):
            self.decide(insp, "10", "pass", warehouse_id=self.quar)
        self.decide(insp, "10", "pass", warehouse_id=second)
        self.assertEqual((self.stock(second), self.stock(self.main), self.stock(self.quar)), (100, 0, 0))

    def test_rework_is_inspected_again(self) -> None:
        self.template()
        first = self.decide(self.receive(self.item), "12", "pass")["ncrs"][0]
        again = self.settle(first["id"], "rework")["reinspections"][0]
        again = self.svc.get_inspection(*self.ctx, again["id"])
        self.assertEqual((again["held_qty"], len(again["checks"])), (100, 2))
        with self.assertRaisesRegex(ValueError, "inspected again"):
            self.svc.waive_inspection(*self.ctx, again["id"], {"reason": "x"}, self.user)
        done = self.decide(again, "10, 12", "pass", qty_accepted=80)
        self.assertEqual((self.stock(self.main), self.stock(self.quar), done["ncrs"][0]["held_qty"]), (80, 20, 20))
        self.assertEqual(self.svc.get_ncr(*self.ctx, first["id"])["status"], "closed")
        self.settle(done["ncrs"][0]["id"], "return_to_vendor")
        self.assertEqual(self.stock(self.quar), 0)
        self.assert_books_match()

    def test_every_check_needs_a_result_and_exceptions_a_reason(self) -> None:
        self.template()
        insp = self.receive(self.item)
        with self.assertRaisesRegex(ValueError, "Finish"):
            self.decide(insp, "10")
        with self.assertRaisesRegex(ValueError, "remarks"):
            self.decide(insp, "10", "fail", qty_accepted=100)
        self.assertEqual(self.decide(insp, "10", "fail", qty_accepted=100, remarks="Cosmetic")["status"], "passed")

    def test_waiving_releases_stock_with_a_reason(self) -> None:
        self.template()
        insp = self.receive(self.item)
        with self.assertRaisesRegex(ValueError, "reason"):
            self.svc.waive_inspection(*self.ctx, insp["id"], {}, self.user)
        self.svc.waive_inspection(*self.ctx, insp["id"], {"reason": "Line down"}, self.user)
        self.assertEqual((self.stock(self.main), self.stock(self.quar)), (100, 0))


class TestProductionAndDispatch(QualityCase):
    def job_card(self):
        class Orders:
            @staticmethod
            def get_work_order(tid, cid, wo_id):
                return {"wo_no": "WO-1", "item_id": self.item, "batch_no": None}
        self.app.services["manufacturing"] = Orders()
        self.app.events.publish("mfg.job_card.qc_requested", {"id": "jc1", "company_id": self.cid, "wo_id": "wo1", "name": "Assembly", "qty_good": 20.0}, tenant_id=self.tid)
        row = self.svc.list_inspections(*self.ctx, "pending")[0]
        return self.svc.get_inspection(*self.ctx, row["id"])

    def test_operation_check_answers_the_job_card(self) -> None:
        self.template(gate="in_process", operation="Assembly")
        insp = self.job_card()
        self.assertEqual((insp["ref_no"], insp["qty"], len(insp["checks"])), ("WO-1 · Assembly", 20, 2))
        with self.assertRaisesRegex(ValueError, "as a whole"):
            self.decide(insp, "12", "pass", qty_accepted=5)
        ncr = self.decide(insp, "12", "pass")["ncrs"][0]
        self.assertEqual((self.events[-1][0], self.events[-1][1]["ref_id"]), ("failed", "jc1"))
        again = self.svc.get_inspection(*self.ctx, self.settle(ncr["id"], "rework")["reinspections"][0]["id"])
        self.decide(again, "10", "pass")
        self.assertEqual((self.events[-1][0], self.events[-1][1]["ref_type"], self.events[-1][1]["ref_id"]), ("passed", "mfg_job_card", "jc1"))

    def test_concession_lets_the_operation_continue(self) -> None:
        ncr = self.decide(self.job_card(), qty_accepted=0)["ncrs"][0]
        self.settle(ncr["id"], "use_as_is")
        self.assertEqual((self.events[-1][0], self.events[-1][1]["ref_id"]), ("passed", "jc1"))

    def test_finished_goods_are_held_and_receipts_of_one_order_add_up(self) -> None:
        self.template(gate="final", item_id=self.item)
        for qty in (30, 20):
            self.inv.record_stock_movement(*self.ctx, self.item, self.main, qty, unit_cost=10, movement_type="production", ref_type="production_run", ref_id="run1")
        rows = self.svc.list_inspections(*self.ctx)
        self.assertEqual([(r["qty"], r["held_qty"]) for r in rows], [(50, 50)])
        self.assertEqual((self.stock(self.main), self.stock(self.quar)), (0, 50))

    def test_serials_follow_their_own_verdict(self) -> None:
        item = self.inv.create_item(*self.ctx, "PUMP", "Pump", standard_cost=5, track_serial=True)["id"]
        self.template(gate="final", item_id=item)
        for serial in ("S1", "S2", "S3"):
            self.inv.record_stock_movement(*self.ctx, item, self.main, 1, unit_cost=5, movement_type="production", serial_no=serial, ref_type="production_run", ref_id="run1")
        insp = self.svc.get_inspection(*self.ctx, self.svc.list_inspections(*self.ctx)[0]["id"])
        self.assertEqual((insp["serial_nos"], insp["held_qty"]), (["S1", "S2", "S3"], 3))
        with self.assertRaisesRegex(ValueError, "serial numbers"):
            self.decide(insp, "12", "pass", qty_accepted=2)
        self.decide(insp, "12", "pass", qty_accepted=2, rejected_serials="S2")
        where = {r["serial_no"]: r["warehouse_id"] for r in self.app.db.fetchall("SELECT * FROM inv_serials")}
        self.assertEqual(where, {"S1": self.main, "S2": self.quar, "S3": self.main})

    def order(self, qty=10):
        self.receive(self.item)
        self.template(gate="pre_dispatch", code="PDI")
        customer = self.sales.create_customer(*self.ctx, "C1", "Customer One")["id"]
        so = self.sales.create_sales_order(*self.ctx, customer, [{"item_id": self.item, "qty": qty, "unit_price": 50}], warehouse_id=self.main)
        row = self.svc._rows("qms_inspections", self.tid, ref_id=so["id"])[0]
        return so, self.svc.get_inspection(*self.ctx, row["id"])

    def cleared(self, so):
        return self.svc.dispatch_clearance(*self.ctx, so["id"])["cleared"]

    def test_dispatch_clearance_follows_the_inspection(self) -> None:
        so, insp = self.order()
        self.assertFalse(self.cleared(so))
        ncr = self.decide(insp, "12", "pass", qty_accepted=8)["ncrs"][0]
        self.assertEqual((self.stock(self.main), self.stock(self.quar), self.cleared(so)), (98, 2, False))
        self.settle(ncr["id"], "scrap")
        self.assertFalse(self.cleared(so))  # the two replacements are not inspected yet
        extra = self.svc.list_inspections(*self.ctx, "pending")[0]
        self.assertEqual(extra["qty"], 2)
        self.decide(self.svc.get_inspection(*self.ctx, extra["id"]), "10", "pass")
        self.assertTrue(self.cleared(so))
        self.sales.deliver_and_invoice(*self.ctx, so["id"], self.main)
        self.assertEqual(self.svc.summary(*self.ctx)["missed_dispatches"], 0)

    def test_sales_cannot_ship_until_the_order_is_cleared(self) -> None:
        so, insp = self.order()
        ship = lambda: self.sales.deliver_and_invoice(*self.ctx, so["id"], self.main)  # noqa: E731
        with self.assertRaisesRegex(ValueError, "Waiting for quality inspection"):
            ship()
        self.assertEqual(self.stock(self.main), 100)
        ncr = self.decide(insp, "12", "pass")["ncrs"][0]
        again = self.svc.get_inspection(*self.ctx, self.settle(ncr["id"], "rework")["reinspections"][0]["id"])
        with self.assertRaisesRegex(ValueError, "Waiting for quality inspection"):
            ship()
        second = self.decide(again, "12", "pass")["ncrs"][0]  # fails a second time
        with self.assertRaisesRegex(ValueError, "Waiting for quality inspection"):
            ship()
        self.settle(second["id"], "use_as_is")
        ship()
        self.assertEqual(self.stock(self.main), 90)

    def test_a_dispatch_that_got_past_the_block_is_reported(self) -> None:
        so, insp = self.order()
        self.app.events.publish(events_schema.SALES_DELIVERY_DISPATCHED, {"delivery": {"order_id": so["id"], "challan_no": "DC-1"}}, tenant_id=self.tid)
        self.assertEqual(self.svc.get_inspection(*self.ctx, insp["id"])["status"], "missed")
        ncr = self.svc.list_ncrs(*self.ctx)[0]
        self.assertEqual((ncr["source"], ncr["severity"], ncr["party_name"]), ("dispatch", "critical", "Customer One"))

    def test_reworked_batch_is_unblocked_when_it_passes(self) -> None:
        self.template()
        ncr = self.decide(self.receive(self.lot, batch="B1"), "12", "pass")["ncrs"][0]
        sell = lambda: self.inv.record_stock_movement(*self.ctx, self.lot, self.main, -5, movement_type="sale", batch_no="B1")  # noqa: E731
        with self.assertRaises(ValueError):
            sell()
        again = self.svc.get_inspection(*self.ctx, self.settle(ncr["id"], "rework")["reinspections"][0]["id"])
        self.decide(again, "10", "pass")
        sell()
        self.assertEqual(self.stock(self.main, self.lot), 95)


class TestImprovement(QualityCase):
    def failed_ncr(self):
        self.template()
        return self.decide(self.receive(self.item), "12", "pass")["ncrs"][0]

    def test_capa_closes_only_after_cause_actions_and_a_check_that_it_worked(self) -> None:
        ncr = self.failed_ncr()
        capa = self.svc.create_capa(*self.ctx, {"source_type": "ncr", "source_id": ncr["id"]}, self.user)
        self.assertEqual((capa["title"], capa["source_no"], capa["status"]), ("Diameter", ncr["ncr_no"], "open"))
        args = (*self.ctx, capa["id"])
        with self.assertRaisesRegex(ValueError, "root cause"):
            self.svc.verify_capa(*args, {"result": "effective", "verification": "ok"}, self.user)
        action = self.svc.add_capa_action(*args, {"description": "Sort stock", "kind": "containment"}, self.user)["actions"][0]
        self.assertEqual(self.svc.finish_capa_action(*self.ctx, action["id"], {"note": "Sorted"}, self.user)["status"], "open")
        self.assertEqual(self.svc.set_root_cause(*args, {"root_cause": "Worn die", "cause_area": "machine", "whys": ["a", ""]}, self.user)["status"], "verification")
        with self.assertRaisesRegex(ValueError, "next"):
            self.svc.verify_capa(*args, {"result": "not_effective", "verification": "Came back"}, self.user)
        again = self.svc.verify_capa(*args, {"result": "not_effective", "verification": "Came back", "next_action": "Replace die"}, self.user)
        self.assertEqual((again["status"], len(again["actions"])), ("in_progress", 2))
        self.svc.finish_capa_action(*self.ctx, again["actions"][1]["id"], {"note": "Replaced"}, self.user)
        self.assertEqual(self.svc.verify_capa(*args, {"result": "effective", "verification": "3 good lots"}, self.user)["status"], "closed")
        with self.assertRaisesRegex(ValueError, "closed"):
            self.svc.add_capa_action(*args, {"description": "More"}, self.user)
        self.assertEqual(self.svc.get_ncr(*self.ctx, ncr["id"])["capas"][0]["capa_no"], capa["capa_no"])

    def test_complaint_leads_to_ncr_and_resolution(self) -> None:
        with self.assertRaisesRegex(ValueError, "customer"):
            self.svc.create_complaint(*self.ctx, {"subject": "Rust"}, self.user)
        body = {"subject": "Rust", "customer_name": "Walk-in", "item_id": self.item, "severity": "critical", "received_on": "2026-01-01"}
        complaint = self.svc.create_complaint(*self.ctx, body, self.user)
        self.assertEqual((complaint["respond_by"], complaint["overdue"]), ("2026-01-03", True))
        self.assertEqual(self.svc.summary(*self.ctx)["attention"]["complaints_overdue"], 1)
        ncr = self.svc.complaint_to_ncr(*self.ctx, complaint["id"], {}, self.user)
        self.assertEqual((ncr["source"], ncr["party_name"]), ("complaint", "Walk-in"))
        with self.assertRaisesRegex(ValueError, "already has"):
            self.svc.complaint_to_ncr(*self.ctx, complaint["id"], {}, self.user)
        self.settle(ncr["id"], "scrap")
        done = self.svc.resolve_complaint(*self.ctx, complaint["id"], {"findings": "No oil", "resolution": "replaced"}, self.user)
        self.assertEqual((done["status"], done["overdue"]), ("resolved", False))

    def gauge(self, *calibrations):
        gauge = self.svc.create_equipment(*self.ctx, {"code": "MIC", "name": "Micrometer", "interval_days": 365}, self.user)["id"]
        for days_ago, result in calibrations:
            self.calibrate(gauge, days_ago, result)
        return gauge

    def calibrate(self, gauge, days_ago, result):
        date = (dt.date.today() - dt.timedelta(days=days_ago)).isoformat()
        return self.svc.record_calibration(*self.ctx, gauge, {"calibrated_on": date, "result": result}, self.user)

    def measure(self, insp, gauge):
        return self.svc.record_results(*self.ctx, insp["id"], {"checks": [{"id": insp["checks"][0]["id"], "readings": "10", "equipment_id": gauge}]}, self.user)

    def test_only_calibrated_equipment_can_be_used(self) -> None:
        self.template()
        insp, gauge = self.receive(self.item), self.gauge()
        with self.assertRaisesRegex(ValueError, "not calibrated"):
            self.measure(insp, gauge)
        self.calibrate(gauge, 400, "passed")
        with self.assertRaisesRegex(ValueError, "overdue"):
            self.measure(insp, gauge)
        self.assertEqual(self.calibrate(gauge, 340, "passed")["state"], "due_soon")
        self.assertEqual(self.measure(insp, gauge)["checks"][0]["equipment"], "MIC")
        self.assertEqual(self.calibrate(gauge, 500, "failed")["state"], "due_soon")  # an old record typed in late

    def test_failed_calibration_lists_the_readings_in_doubt(self) -> None:
        self.template()
        insp, gauge = self.receive(self.item), self.gauge((10, "passed"))
        self.measure(insp, gauge)
        failed = self.calibrate(gauge, 0, "failed")
        self.assertEqual((failed["state"], [i["id"] for i in failed["in_doubt"]["inspections"]]), ("out_of_service", [insp["id"]]))

    def test_certificate_keeps_its_own_copy_and_needs_a_clean_result(self) -> None:
        self.template()
        bad = self.decide(self.receive(self.lot, batch="B1"), "10, 12", "pass", qty_accepted=60)
        with self.assertRaisesRegex(ValueError, "check failed"):
            self.svc.issue_certificate(*self.ctx, bad["id"], {}, self.user)
        insp = self.receive(self.lot, batch="B2")
        with self.assertRaisesRegex(ValueError, "pending"):
            self.svc.issue_certificate(*self.ctx, insp["id"], {}, self.user)
        self.decide(insp, "10", "pass")
        coa = self.svc.issue_certificate(*self.ctx, insp["id"], {"customer_name": "Acme"}, self.user)
        self.assertEqual((coa["content"]["batch_no"], coa["content"]["qty"], coa["content"]["checks"][0]["readings"]), ("B2", 100, [10]))
        self.assertEqual(self.svc.revoke_certificate(*self.ctx, coa["id"], {"reason": "Recall"}, self.user)["status"], "revoked")

    def test_batch_history_joins_stock_and_quality(self) -> None:
        self.template()
        self.decide(self.receive(self.lot, batch="B1"), "10, 12", "pass", qty_accepted=60)
        history = self.svc.batch_history(*self.ctx, self.lot, "B1")
        self.assertEqual({s["warehouse"]: s["qty"] for s in history["stock"]}, {"Main Warehouse": 60, "Quarantine / QC Hold": 40})
        self.assertEqual((history["suppliers"], history["timeline"][0]["title"]), (["Vendor One"], "Received from supplier"))
        self.assertEqual({t["kind"] for t in history["timeline"]}, {"stock", "inspection", "ncr"})
        self.assertEqual([(b["batch_no"], b["qty"]) for b in self.svc.list_batches(*self.ctx)], [("B1", 100)])
        with self.assertRaises(KeyError):
            self.svc.batch_history(*self.ctx, self.lot, "NOPE")


class TestManualAndAccess(QualityCase):
    def test_reported_problem_can_quarantine_stock(self) -> None:
        self.receive(self.item)
        body = {"defect": "Dented", "item_id": self.item, "qty": 5, "quarantine": True}
        with self.assertRaisesRegex(ValueError, "not that much"):
            self.svc.create_ncr(*self.ctx, {**body, "qty": 500}, self.user)
        ncr = self.svc.create_ncr(*self.ctx, body, self.user)
        self.assertEqual((self.stock(self.main), ncr["held_qty"]), (95, 5))
        self.settle(ncr["id"], "use_as_is")
        self.assertEqual(self.stock(self.main), 100)

    def test_roles_and_isolation(self) -> None:
        self.svc.setup(*self.ctx)
        self.assertEqual(self.svc.setup(*self.ctx)["roles_created"], [])
        self.app.auth.create_user(self.tid, "i@x.in", "I", "Password1", ["QualityInspector"])
        token = self.app.auth.authenticate(self.tid, "i@x.in", "Password1")["access_token"]
        call = lambda method, path, body=None: self.app.handle_api(method, "/api/v1/qms" + path, {}, {"Authorization": f"Bearer {token}"}, body)[0]  # noqa: E731
        self.template()
        insp = self.receive(self.item)
        self.assertEqual(call("GET", f"/inspections/{insp['id']}"), 200)
        self.assertEqual(call("GET", "/options"), 200)
        self.assertEqual(call("POST", f"/inspections/{insp['id']}/results", {"checks": []}), 200)
        self.assertEqual(call("POST", f"/inspections/{insp['id']}/waive", {"reason": "x"}), 403)
        self.assertEqual(call("POST", "/templates", {}), 403)
        with self.assertRaises(KeyError):
            self.svc.get_inspection("other", self.cid, insp["id"])
        with self.assertRaises(KeyError):
            self.svc.get_inspection(self.tid, "other", insp["id"])

    def test_sample_data_loads_once(self) -> None:
        self.app.services["qms"].finance.ensure_default_coa(*self.ctx)
        from packages.modules.qms.demo import load_sample_data
        load_sample_data(self.svc, *self.ctx, self.user)
        self.assertEqual(sorted(r["status"] for r in self.svc.list_inspections(*self.ctx)), ["failed", "partial", "passed", "pending", "pending", "pending", "pending"])
        self.assert_books_match()
        with self.assertRaisesRegex(ValueError, "already loaded"):
            load_sample_data(self.svc, *self.ctx, self.user)


if __name__ == "__main__":
    unittest.main()
