from __future__ import annotations

import datetime as dt
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.contracts import events_schema


class ManufacturingCase(unittest.TestCase):
    """A small factory: FG is made from SUB (made), RAW and a phantom KIT of screws."""

    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.svc = self.app.services["manufacturing"]
        self.inv = self.app.services["inventory"]
        self.fin = self.app.services["finance"]
        self.ctx = (self.tid, self.cid)
        self.maker = self.app.auth.create_user(self.tid, "maker@x.in", "Maker", "Password1", ["Admin"])["id"]
        self.checker = self.app.auth.create_user(self.tid, "checker@x.in", "Checker", "Password1", ["Admin"])["id"]
        self.main = self.inv.ensure_default_warehouses(*self.ctx)["MAIN"]["id"]
        self.raw = self.item("RAW", cost=10, stock=1000)
        self.screw = self.item("SCREW", cost=1, stock=1000)
        self.kit = self.item("KIT")
        self.sub = self.item("SUB")
        self.fg = self.item("FG")

    def tearDown(self) -> None:
        self.app.db.close()

    def item(self, sku, cost=0, stock=0, actual=None, **kw):
        iid = self.inv.create_item(*self.ctx, sku, sku, standard_cost=cost, **kw)["id"]
        if stock:
            value = stock * (actual or cost)
            self.inv.record_stock_movement(*self.ctx, iid, self.main, stock, unit_cost=actual or cost, movement_type="opening")
            self.fin.post_journal_entry(*self.ctx, [{"account_code": "1200", "debit": value}, {"account_code": "3000", "credit": value}], "opening")
        return iid

    def stock(self, item_id, warehouse=None):
        return self.inv.get_stock_balance(*self.ctx, item_id, warehouse or self.main)["on_hand"]

    def gl(self, code):
        return self.fin.get_account_balance(*self.ctx, code)["balance"]

    def bom(self, item_id, lines, **kw):
        bom = self.svc.create_bom(*self.ctx, {"item_id": item_id, "lines": lines, **kw}, self.maker)
        return self.svc.activate_bom(*self.ctx, bom["id"], self.maker)

    def center(self, code="WC", **kw):
        return self.svc.create_work_center(*self.ctx, {"code": code, "name": code, "labour_rate": 60, "machine_rate": 120, "overhead_rate": 30, **kw}, self.maker)["id"]

    def routing(self, *ops, code="RT"):
        return self.svc.create_routing(*self.ctx, {"code": code, "name": code, "operations": list(ops)}, self.maker)["id"]

    def order(self, item_id, qty, release=True, **kw):
        wo = self.svc.create_work_order(*self.ctx, {"item_id": item_id, "qty": qty, **kw}, self.maker)
        return self.svc.release_work_order(*self.ctx, wo["id"], {}, self.maker) if release else wo

    def assert_books_match(self):
        """Stock value equals the inventory account, WIP equals the WIP account, and the trial balance holds."""
        stock = sum(float(r["total_value"]) for r in self.app.db.fetchall("SELECT total_value FROM inv_stock_ledger"))
        self.assertAlmostEqual(stock, self.gl("1200"), places=2)
        self.assertTrue(self.svc.wip_report(*self.ctx)["matches_ledger"])


class TestEngineering(ManufacturingCase):
    def test_multi_level_explosion_passes_through_phantoms(self) -> None:
        self.bom(self.kit, [{"item_id": self.screw, "qty": 4}], is_phantom=True)
        self.bom(self.sub, [{"item_id": self.raw, "qty": 2, "scrap_pct": 10}])
        bom = self.bom(self.fg, [{"item_id": self.sub, "qty": 1}, {"item_id": self.kit, "qty": 2}, {"item_id": self.screw, "qty": 1}])
        tree = self.svc.explode_bom(*self.ctx, bom["id"], 10)
        self.assertEqual(tree["children"][0]["children"][0]["qty"], 22.0)
        wo = self.order(self.fg, 10, release=False)
        need = {m["sku"]: m["qty_required"] for m in wo["materials"]}
        self.assertEqual(need, {"SUB": 10.0, "SCREW": 90.0})
        self.assertEqual(self.svc.cost_rollup(*self.ctx, bom["id"])["unit_cost"], 31.0)  # 22 + 9
        with self.assertRaisesRegex(ValueError, "phantom"):
            self.order(self.kit, 1)

    def test_bom_loops_are_refused(self) -> None:
        self.bom(self.sub, [{"item_id": self.raw, "qty": 1}])
        self.bom(self.fg, [{"item_id": self.sub, "qty": 1}])
        with self.assertRaisesRegex(ValueError, "loops"):
            self.bom(self.raw, [{"item_id": self.fg, "qty": 1}])

    def test_recipe_percentages_and_unit_conversion(self) -> None:
        with self.assertRaisesRegex(ValueError, "not 100"):
            self.bom(self.fg, [{"item_id": self.raw, "formula_pct": 60}], bom_type="recipe", base_qty=200)
        bom = self.bom(self.fg, [{"item_id": self.raw, "formula_pct": 75}, {"item_id": self.screw, "formula_pct": 25}], bom_type="recipe", base_qty=200)
        self.assertEqual([line["qty"] for line in bom["lines"]], [150.0, 50.0])
        self.inv.set_uom_conversion(self.tid, "BOX", "PCS", 12)
        self.assertEqual(self.bom(self.sub, [{"item_id": self.screw, "qty": 2, "uom": "BOX"}])["lines"][0]["qty"], 24.0)

    def test_change_note_needs_a_second_person_and_switches_versions(self) -> None:
        bom = self.bom(self.fg, [{"item_id": self.raw, "qty": 2}])
        old_order = self.order(self.fg, 5)
        with self.assertRaises(ValueError):
            self.svc.update_bom(*self.ctx, bom["id"], {"lines": [{"item_id": self.raw, "qty": 3}]}, self.maker)
        ecn = self.svc.create_ecn(*self.ctx, {"bom_id": bom["id"], "title": "Thicker"}, self.maker)
        self.svc.update_bom(*self.ctx, ecn["to_bom_id"], {"lines": [{"item_id": self.raw, "qty": 3}]}, self.maker)
        self.svc.submit_ecn(*self.ctx, ecn["id"], self.maker)
        with self.assertRaises(ValueError):
            self.svc.update_bom(*self.ctx, ecn["to_bom_id"], {"lines": [{"item_id": self.raw, "qty": 9}]}, self.maker)
        with self.assertRaises(PermissionError):
            self.svc.decide_ecn(*self.ctx, ecn["id"], {"decision": "approved"}, self.maker)
        # Decided on the central approvals screen, not in this module
        request = self.svc.get_ecn(*self.ctx, ecn["id"])["approval_request_id"]
        self.app.approvals.decide(self.tid, request, self.checker, "approved")
        done = self.svc.implement_ecn(*self.ctx, ecn["id"], {}, self.maker)
        self.assertEqual((done["status"], done["changes"][0]["old_qty"], done["changes"][0]["new_qty"]), ("implemented", 2.0, 3.0))
        self.assertEqual(self.svc.get_bom(*self.ctx, bom["id"])["status"], "obsolete")
        self.assertEqual(self.order(self.fg, 5)["materials"][0]["qty_required"], 15.0)
        self.assertEqual(self.svc.get_work_order(*self.ctx, old_order["id"])["materials"][0]["qty_required"], 10.0)

    def test_future_change_note_applies_from_its_date(self) -> None:
        bom = self.bom(self.fg, [{"item_id": self.raw, "qty": 2}])
        ecn = self.svc.create_ecn(*self.ctx, {"bom_id": bom["id"], "title": "Later"}, self.maker)
        self.svc.update_bom(*self.ctx, ecn["to_bom_id"], {"lines": [{"item_id": self.raw, "qty": 3}]}, self.maker)
        self.svc.submit_ecn(*self.ctx, ecn["id"], self.maker)
        self.svc.decide_ecn(*self.ctx, ecn["id"], {"decision": "approved"}, self.checker)
        self.svc.implement_ecn(*self.ctx, ecn["id"], {"effective_date": "2999-01-01"}, self.maker)
        self.assertEqual(self.order(self.fg, 1, release=False)["bom_id"], bom["id"])
        self.assertEqual(self.order(self.fg, 1, release=False, planned_start="2999-01-01")["bom_id"], ecn["to_bom_id"])


class TestProduction(ManufacturingCase):
    def test_full_order_with_operations_costs_and_variance(self) -> None:
        wc = self.center()
        rt = self.routing({"seq": 10, "name": "Cut", "work_center_id": wc, "setup_minutes": 10, "run_minutes": 5},
                          {"seq": 20, "name": "Test", "work_center_id": wc, "run_minutes": 1, "qc_required": True})
        self.bom(self.fg, [{"item_id": self.raw, "qty": 2, "operation_seq": 10}, {"item_id": self.screw, "qty": 4, "issue_method": "backflush"}], routing_id=rt)
        wo = self.order(self.fg, 10)
        # material 200 + 40; 70 minutes at 210 per hour = 245
        self.assertEqual(wo["std_unit_cost"], 48.5)
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.raw, self.main)["available"], 980.0)
        cut, test = wo["job_cards"]
        args = (*self.ctx, wo["id"])

        self.svc.issue_materials(*args, {}, self.maker)
        with self.assertRaisesRegex(ValueError, "already been issued"):
            self.svc.issue_materials(*args, {}, self.maker)
        with self.assertRaisesRegex(ValueError, "Nothing to work on"):
            self.svc.start_job_card(*self.ctx, test["id"], {}, self.maker)
        self.svc.report_job_card(*self.ctx, cut["id"], {"minutes": 80, "qty_good": 9, "qty_rejected": 1, "reject_reason": "Crack", "complete": True}, self.maker)
        with self.assertRaisesRegex(ValueError, "Only 9"):
            self.svc.report_job_card(*self.ctx, test["id"], {"qty_good": 10}, self.maker)
        self.svc.report_job_card(*self.ctx, test["id"], {"minutes": 10, "qty_good": 9, "complete": True}, self.maker)
        with self.assertRaisesRegex(ValueError, "Only 0"):  # the quality gate is still open
            self.svc.receive_production(*args, {"qty_good": 9}, self.maker)
        self.app.events.publish(events_schema.QMS_INSPECTION_PASSED, {"ref_type": "mfg_job_card", "ref_id": test["id"]}, tenant_id=self.tid)
        done = self.svc.receive_production(*args, {"qty_good": 9}, self.maker)

        self.assertEqual(done["status"], "completed")
        self.assertEqual((self.stock(self.fg), self.stock(self.raw), self.stock(self.screw)), (9.0, 980.0, 960.0))
        self.assert_books_match()
        cost = self.svc.production_cost(*args)
        self.assertEqual(cost["actual_total"], 555.0)  # 240 material + 90 minutes at 210 per hour
        self.svc.close_work_order(*args, self.maker)
        self.assertEqual(self.gl("5220"), 118.5)  # 555 less 9 x 48.5
        self.assertEqual((self.gl("1210"), self.gl("5300")), (0.0, -315.0))
        self.assert_books_match()

    def test_co_products_by_products_and_scrap_share_the_cost(self) -> None:
        co, by, scrap = self.item("CO"), self.item("BY"), self.item("CHIPS")
        self.bom(self.fg, [{"item_id": self.raw, "qty": 100}], base_qty=10, outputs=[
            {"item_id": co, "output_type": "co_product", "qty": 5, "cost_share_pct": 20},
            {"item_id": by, "output_type": "by_product", "qty": 10, "unit_value": 5},
            {"item_id": scrap, "output_type": "scrap", "qty": 5, "unit_value": 10}])
        wo = self.order(self.fg, 10)
        self.svc.issue_materials(*self.ctx, wo["id"], {}, self.maker)
        self.svc.receive_production(*self.ctx, wo["id"], {"qty_good": 4}, self.maker)
        done = self.svc.receive_production(*self.ctx, wo["id"], {"qty_good": 6}, self.maker)
        self.assertEqual(wo["std_unit_cost"], 72.0)  # (1000 - 100 recovery) x 80% / 10
        self.assertEqual({o["sku"]: (o["qty_received"], o["unit_value"]) for o in done["outputs"]}, {"CO": (5.0, 36.0), "BY": (10.0, 5.0), "CHIPS": (5.0, 10.0)})
        self.assertEqual(self.stock(scrap), 0.0)  # it went to the scrap warehouse
        self.assertEqual(done["wip_value"], 0.0)
        self.assert_books_match()

    def test_shortages_reservations_returns_and_cancel(self) -> None:
        self.bom(self.fg, [{"item_id": self.raw, "qty": 100}])
        first = self.order(self.fg, 6)
        second = self.svc.create_work_order(*self.ctx, {"item_id": self.fg, "qty": 6}, self.maker)
        with self.assertRaisesRegex(ValueError, "RAW .short by 200"):
            self.svc.release_work_order(*self.ctx, second["id"], {}, self.maker)
        self.assertEqual(self.svc.get_work_order(*self.ctx, second["id"])["status"], "draft")
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.raw, self.main)["reserved"], 600.0)
        self.svc.release_work_order(*self.ctx, second["id"], {"allow_shortage": True}, self.maker)
        with self.assertRaisesRegex(ValueError, "Not enough free stock"):
            self.svc.issue_materials(*self.ctx, second["id"], {}, self.maker)
        self.svc.cancel_work_order(*self.ctx, second["id"], self.maker)

        mat = first["materials"][0]["id"]
        self.svc.issue_materials(*self.ctx, first["id"], {"lines": [{"material_id": mat, "qty": 250}]}, self.maker)
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.raw, self.main)["reserved"], 350.0)
        with self.assertRaisesRegex(ValueError, "already been booked"):
            self.svc.cancel_work_order(*self.ctx, first["id"], self.maker)
        self.svc.return_material(*self.ctx, first["id"], {"material_id": mat, "qty": 250}, self.maker)
        self.svc.cancel_work_order(*self.ctx, first["id"], self.maker)
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.raw, self.main)["available"], 1000.0)
        self.assert_books_match()

    def test_receiving_without_issued_materials_needs_an_override(self) -> None:
        self.bom(self.fg, [{"item_id": self.raw, "qty": 2}])
        wo = self.order(self.fg, 10)
        args, mat = (*self.ctx, wo["id"]), wo["materials"][0]["id"]
        self.svc.issue_materials(*args, {"lines": [{"material_id": mat, "qty": 8}]}, self.maker)
        self.svc.receive_production(*args, {"qty_good": 4}, self.maker)
        with self.assertRaisesRegex(ValueError, "12 PCS of RAW"):
            self.svc.receive_production(*args, {"qty_good": 6}, self.maker)
        done = self.svc.receive_production(*args, {"qty_good": 6, "allow_unissued": True}, self.maker)
        self.assertEqual((done["status"], done["wip_value"]), ("completed", -120.0))
        # The forgotten issue can still be booked before closing, and leaves nothing reserved
        self.svc.issue_materials(*args, {"lines": [{"material_id": mat, "qty": 5}]}, self.maker)
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.raw, self.main)["reserved"], 0.0)
        fixed = self.svc.issue_materials(*args, {}, self.maker)
        self.assertEqual((fixed["status"], fixed["wip_value"]), ("completed", 0.0))
        self.svc.close_work_order(*args, self.maker)
        self.assertEqual(self.gl("5220"), 0.0)
        self.assert_books_match()

    def test_failed_receipt_leaves_nothing_behind(self) -> None:
        self.bom(self.fg, [{"item_id": self.raw, "qty": 1, "issue_method": "backflush"}, {"item_id": self.screw, "qty": 200, "issue_method": "backflush"}])
        wo = self.svc.create_work_order(*self.ctx, {"item_id": self.fg, "qty": 10}, self.maker)
        self.svc.release_work_order(*self.ctx, wo["id"], {"allow_shortage": True}, self.maker)
        with self.assertRaisesRegex(ValueError, "SCREW"):
            self.svc.receive_production(*self.ctx, wo["id"], {"qty_good": 10}, self.maker)
        self.assertEqual((self.stock(self.raw), self.stock(self.fg)), (1000.0, 0.0))
        self.assertEqual(self.svc.get_work_order(*self.ctx, wo["id"])["status"], "released")
        self.assert_books_match()

    def test_batch_and_serial_tracking(self) -> None:
        batch = self.inv.create_item(*self.ctx, "RESIN", "Resin", standard_cost=5, track_batch=True)["id"]
        serial = self.inv.create_item(*self.ctx, "UNIT", "Unit", track_serial=True)["id"]
        self.inv.record_stock_movement(*self.ctx, batch, self.main, 50, unit_cost=5, batch_no="R1")
        self.bom(serial, [{"item_id": batch, "qty": 2}])
        wo = self.order(serial, 2)
        with self.assertRaisesRegex(ValueError, "batch number"):
            self.svc.issue_materials(*self.ctx, wo["id"], {}, self.maker)
        line = {"material_id": wo["materials"][0]["id"], "qty": 4, "batch_no": "R1"}
        self.svc.issue_materials(*self.ctx, wo["id"], {"lines": [line]}, self.maker)
        with self.assertRaisesRegex(ValueError, "2 different serial"):
            self.svc.receive_production(*self.ctx, wo["id"], {"qty_good": 2, "serial_nos": ["A", "A"]}, self.maker)
        done = self.svc.receive_production(*self.ctx, wo["id"], {"qty_good": 2, "serial_nos": ["A", "B"]}, self.maker)
        self.assertEqual((done["status"], self.stock(serial)), ("completed", 2.0))

    def test_clock_machine_and_downtime(self) -> None:
        wc = self.center()
        machine = self.svc.create_machine(*self.ctx, {"work_center_id": wc, "code": "M1", "name": "M1"}, self.maker)["id"]
        self.bom(self.fg, [{"item_id": self.raw, "qty": 1}], routing_id=self.routing({"name": "Run", "work_center_id": wc, "run_minutes": 6}))
        card = self.order(self.fg, 10)["job_cards"][0]["id"]
        other = self.order(self.fg, 10)["job_cards"][0]["id"]
        clock = ["2026-12-01T09:00:00+00:00"]
        self.svc.now = lambda: clock[0]
        self.svc.start_job_card(*self.ctx, card, {"machine_id": machine, "operator_name": "Ravi"}, self.maker)
        with self.assertRaisesRegex(ValueError, "running"):
            self.svc.start_job_card(*self.ctx, other, {"machine_id": machine}, self.maker)
        clock[0] = "2026-12-01T09:30:00+00:00"
        stop = self.svc.start_downtime(*self.ctx, {"work_center_id": wc, "machine_id": machine, "reason": "Belt"}, self.maker)
        with self.assertRaisesRegex(ValueError, "down"):
            self.svc.start_job_card(*self.ctx, card, {}, self.maker)
        clock[0] = "2026-12-01T09:50:00+00:00"
        self.assertEqual(self.svc.end_downtime(*self.ctx, stop["id"], self.maker)["minutes"], 20.0)
        self.svc.start_job_card(*self.ctx, card, {}, self.maker)
        clock[0] = "2026-12-01T10:40:00+00:00"
        done = self.svc.report_job_card(*self.ctx, card, {"qty_good": 8, "qty_rejected": 2, "reject_reason": "Bent", "complete": True}, self.maker)
        self.assertEqual((done["status"], done["actual_minutes"]), ("completed", 80.0))
        report = self.svc.efficiency_report(*self.ctx, "2026-12-01", "2026-12-02")[0]
        # 80 of 100 minutes running, 60 earned in 80, 8 good of 10
        self.assertEqual((report["availability_pct"], report["performance_pct"], report["quality_pct"], report["oee_pct"]), (80.0, 75.0, 80.0, 48.0))
        self.assert_books_match()

    def test_other_companies_and_tenants_cannot_see_an_order(self) -> None:
        self.bom(self.fg, [{"item_id": self.raw, "qty": 1}])
        wo = self.order(self.fg, 1)["id"]
        other = self.app.tenancy.create_company(self.tid, "OTHER", "Other")["id"]
        tenant = self.app.tenancy.create_tenant("t2", "T2")["id"]
        for ctx in ((self.tid, other), (tenant, self.cid)):
            with self.assertRaises(KeyError):
                self.svc.get_work_order(*ctx, wo)


class TestPlanning(ManufacturingCase):
    def setUp(self) -> None:
        super().setUp()
        self.today = dt.date.today()
        self.week = lambda n: (self.today + dt.timedelta(days=7 * n)).isoformat()
        self.sales = self.app.services["sales"]
        self.customer = self.sales.create_customer(*self.ctx, "C1", "Customer")["id"]

    def sell(self, item_id, qty):
        return self.sales.create_sales_order(*self.ctx, self.customer, [{"item_id": item_id, "qty": qty, "unit_price": 1}], reserve_stock=False)

    def params(self, item_id, **kw):
        self.svc.set_item_params(*self.ctx, {"item_id": item_id, "lead_time_days": 0, **kw}, self.maker)

    def suggestions(self, run):
        return {(o["sku"], o["supply_type"]): o["qty"] for o in run["orders"] if o["status"] == "suggested"}

    def test_mrp_nets_each_level_and_does_not_repeat_itself(self) -> None:
        self.bom(self.sub, [{"item_id": self.raw, "qty": 5}])
        self.bom(self.fg, [{"item_id": self.sub, "qty": 2}, {"item_id": self.raw, "qty": 1}])
        self.params(self.raw, lot_policy="min_multiple", min_lot=500, lot_size=100, safety_stock=50)
        self.sell(self.fg, 150)
        run = self.svc.run_mrp(*self.ctx, {}, self.maker)
        # RAW: 150 + 1500 needed + 50 safety - 1000 in stock = 700
        self.assertEqual(self.suggestions(run), {("FG", "make"): 150.0, ("SUB", "make"): 300.0, ("RAW", "buy"): 700.0})
        raw = next(o for o in run["orders"] if o["sku"] == "RAW")
        self.assertEqual({p["source"] for p in raw["pegging"]}, {"FG", "SUB"})
        for order in run["orders"]:
            self.svc.convert_mrp_order(*self.ctx, order["id"], {}, self.maker)
        self.assertEqual(self.suggestions(self.svc.run_mrp(*self.ctx, {}, self.maker)), {})
        # Buying the requisition must not make it count twice
        vendor = self.app.services["procurement"].create_vendor(*self.ctx, "V1", "Vendor")["id"]
        self.app.services["procurement"].create_po(*self.ctx, vendor, [{"item_id": self.raw, "qty": 700, "unit_cost": 10}])
        self.sell(self.raw, 100)
        self.assertEqual(self.suggestions(self.svc.run_mrp(*self.ctx, {}, self.maker)), {("RAW", "expedite"): 700.0, ("RAW", "buy"): 500.0})

    def test_orders_consume_the_forecast_and_the_schedule_covers_it(self) -> None:
        self.bom(self.fg, [{"item_id": self.raw, "qty": 1}])
        self.params(self.fg, lot_policy="fixed", lot_size=25)
        for n in range(3):
            self.svc.set_forecast(*self.ctx, {"item_id": self.fg, "week": self.week(n), "qty": 40}, self.maker)
        self.sell(self.fg, 60)
        mps = self.svc.generate_mps(*self.ctx, {"weeks": 4}, self.maker)
        # Needs 60 now, then 20, then 40, bought in lots of 25
        self.assertEqual([m["qty"] for m in mps], [75.0, 25.0, 25.0])
        self.svc.set_mps(*self.ctx, {"item_id": self.fg, "week": self.week(0), "qty": 200}, self.maker)
        self.assertEqual([m["status"] for m in self.svc.generate_mps(*self.ctx, {"weeks": 4}, self.maker)], ["firm"])
        run = self.svc.run_mrp(*self.ctx, {"weeks": 4}, self.maker)
        self.assertEqual(self.suggestions(run), {("FG", "make"): 200.0})
        made = self.svc.convert_mrp_order(*self.ctx, run["orders"][0]["id"], {}, self.maker)
        self.assertEqual(self.svc.list_mps(*self.ctx)[0]["wo_id"], made["id"])
        self.assertEqual(self.suggestions(self.svc.run_mrp(*self.ctx, {"weeks": 4}, self.maker)), {})

    def test_promised_dates_set_the_due_date_and_use_up_the_nearest_forecast(self) -> None:
        self.bom(self.fg, [{"item_id": self.raw, "qty": 1}])
        self.params(self.fg)
        for n in range(6):
            self.svc.set_forecast(*self.ctx, {"item_id": self.fg, "week": self.week(n), "qty": 40}, self.maker)
        line = [{"item_id": self.fg, "qty": 60, "unit_price": 1}]
        self.sales.create_sales_order(*self.ctx, self.customer, line, reserve_stock=False, deliver_by=self.week(4))
        far = self.sales.create_sales_order(*self.ctx, self.customer, line, reserve_stock=False, deliver_by=self.week(20))
        due = {}
        for o in self.svc.run_mrp(*self.ctx, {"weeks": 6}, self.maker)["orders"]:
            if o["sku"] == "FG":
                due[o["due_date"]] = due.get(o["due_date"], 0) + o["qty"]
        monday = lambda n: (dt.date.fromisoformat(self.week(n)) - dt.timedelta(days=self.today.weekday())).isoformat()  # noqa: E731
        # 60 in week 4 uses that week's 40 and 20 of week 3. The order beyond the horizon uses none.
        wanted: dict = {}
        for day, qty in ((self.week(0), 40), (monday(1), 40), (monday(2), 40), (monday(3), 20), (self.week(4), 60), (monday(5), 40), (self.week(20), 60)):
            wanted[day] = wanted.get(day, 0) + qty
        self.assertEqual(due, wanted)
        self.assertNotIn(monday(20), {m["week_start"] for m in self.svc.generate_mps(*self.ctx, {"weeks": 6}, self.maker)})
        self.sales.set_order_terms(*self.ctx, far["id"], {"deliver_by": self.week(1), "non_cancellable": True})
        self.assertEqual(self.sales.get_sales_order(self.tid, far["id"])["lines"][0]["promised_date"], self.week(1))
        with self.assertRaisesRegex(ValueError, "non-cancellable"):
            self.sales.cancel_sales_order(*self.ctx, far["id"])
        with self.assertRaisesRegex(ValueError, "delivery date"):
            self.sales.create_sales_order(*self.ctx, self.customer, line, deliver_by="soon")

    def test_split_deliveries_arrive_on_their_own_days(self) -> None:
        proc = self.app.services["procurement"]
        vendor = proc.create_vendor(*self.ctx, "V1", "Vendor", advance_pct=30)
        self.assertEqual(vendor["advance_pct"], "30")
        with self.assertRaisesRegex(ValueError, "advance"):
            proc.update_vendor(*self.ctx, vendor["id"], {"advance_pct": 130})
        po = proc.create_po(*self.ctx, vendor["id"], [{"item_id": self.raw, "qty": 100, "unit_cost": 1}])
        proc.receive_grn(*self.ctx, po["id"], self.main, [{"item_id": self.raw, "qty_received": 10}])
        plan = proc.plan_deliveries(*self.ctx, po["id"], {"first_date": self.week(1), "every": "week", "times": 4})["lines"][0]["deliveries"]
        self.assertEqual([(float(c["qty"]), float(c["left"])) for c in plan], [(32.5, 22.5), (22.5, 22.5), (22.5, 22.5), (22.5, 22.5)])
        proc.receive_grn(*self.ctx, po["id"], self.main, [{"item_id": self.raw, "qty_received": 30}])
        coming = self.svc.planning_facts(*self.ctx, [self.raw])["items"][self.raw]["supply"]
        self.assertEqual([(day, float(qty)) for day, qty, _ in coming], [(self.week(2), 15.0), (self.week(3), 22.5), (self.week(4), 22.5)])

    def test_families_and_changeovers(self) -> None:
        wc = self.center()
        self.svc.set_family(*self.ctx, {"item_id": self.fg, "family": "Clear"}, self.maker)
        for minutes in (20, 30):
            self.svc.set_changeover(*self.ctx, {"work_center_id": wc, "from_family": "Clear", "to_family": "Brown", "minutes": minutes}, self.maker)
        found = self.svc.list_changeovers(*self.ctx)
        self.assertEqual(([f["sku"] for f in found["families"]], [float(c["minutes"]) for c in found["changeovers"]]), (["FG"], [30.0]))

    def test_forecast_from_past_sales_keeps_manual_weeks(self) -> None:
        self.sell(self.fg, 48)
        past = (self.today - dt.timedelta(days=14)).isoformat()
        self.app.db.execute("UPDATE sales_orders SET order_date = ?", (past,))
        self.svc.set_forecast(*self.ctx, {"item_id": self.fg, "week": self.week(1), "qty": 99}, self.maker)
        self.svc.generate_forecast(*self.ctx, {"weeks": 3, "lookback_weeks": 12}, self.maker)
        self.assertEqual([f["qty"] for f in self.svc.list_forecasts(*self.ctx)], [4.0, 99.0, 4.0])

    def test_capacity_flags_an_overloaded_week(self) -> None:
        shift = self.svc.create_shift(*self.ctx, {"code": "D", "name": "Day", "start_time": "09:00", "end_time": "17:00", "working_days": "1,2,3,4,5,6,7"}, self.maker)["id"]
        wc = self.center(shift_ids=[shift], efficiency_pct=50)
        self.bom(self.fg, [{"item_id": self.raw, "qty": 1}], routing_id=self.routing({"name": "Run", "work_center_id": wc, "run_minutes": 10}))
        next_monday = (self.today + dt.timedelta(days=7 - self.today.weekday())).isoformat()
        self.svc.add_holiday(*self.ctx, {"date": next_monday, "name": "Holiday"}, self.maker)
        self.order(self.fg, 150, release=False, planned_start=next_monday)
        cell = self.svc.capacity_plan(*self.ctx, 2)["work_centers"][0]["weeks"][1]
        # Six days of 480 minutes at half efficiency
        self.assertEqual((cell["needed_minutes"], cell["available_minutes"], cell["overloaded"]), (1500.0, 1440.0, True))


class TestSubcontracting(ManufacturingCase):
    def setUp(self) -> None:
        super().setUp()
        self.vendor = self.app.services["procurement"].create_vendor(*self.ctx, "V1", "Plater")["id"]

    def test_job_work_with_components(self) -> None:
        self.bom(self.fg, [{"item_id": self.raw, "qty": 2}])
        sc = self.svc.create_subcontract_order(*self.ctx, {"vendor_id": self.vendor, "item_id": self.fg, "qty": 100, "rate": 7, "tds_rate": 1}, self.maker)
        args, mat = (*self.ctx, sc["id"]), sc["materials"][0]["id"]
        with self.assertRaisesRegex(ValueError, "holds 0"):
            self.svc.receive_subcontract(*args, {"qty_good": 10}, self.maker)
        self.svc.send_materials(*args, {"lines": [{"material_id": mat, "qty": 220}], "vehicle_no": "MH12", "challan_date": "2020-01-01"}, self.maker)
        self.assertEqual(self.inv.get_stock_balance(*self.ctx, self.raw)["on_hand"], 780.0)
        self.assert_books_match()
        self.svc.receive_subcontract(*args, {"qty_good": 57, "qty_rejected": 3}, self.maker)
        row = self.svc.job_work_reconciliation(*self.ctx)[0]
        self.assertEqual((row["qty_at_vendor"], row["value_at_vendor"], row["overdue"]), (100.0, 1000.0, True))
        self.assert_books_match()
        done = self.svc.receive_subcontract(*args, {"qty_good": 40}, self.maker)
        self.assertEqual((done["status"], done["charges_accrued"], self.stock(self.fg)), ("received", 679.0, 97.0))
        with self.assertRaisesRegex(ValueError, "still holds RAW"):
            self.svc.close_subcontract(*args, self.maker)
        self.svc.return_from_vendor(*args, {"material_id": mat, "qty": 15}, self.maker)
        self.svc.write_off_at_vendor(*args, {"material_id": mat, "qty": 5, "reason": "Damaged"}, self.maker)
        self.assertEqual(self.gl("2010"), 679.0)
        self.assertEqual(self.svc.bill_subcontract(*args, {}, self.maker)["grand_total"], 794.43)  # + 18% GST - 1% TDS
        self.assertEqual(self.gl("2010"), 0.0)
        self.assertEqual(self.svc.close_subcontract(*args, self.maker)["status"], "closed")
        self.assertEqual(self.svc.job_work_reconciliation(*self.ctx), [])
        self.assert_books_match()

    def test_batches_at_the_vendor_are_used_in_the_order_sent(self) -> None:
        resin = self.inv.create_item(*self.ctx, "RESIN", "Resin", standard_cost=5, track_batch=True)["id"]
        for batch in ("R1", "R2"):
            self.inv.record_stock_movement(*self.ctx, resin, self.main, 10, unit_cost=5, batch_no=batch)
        self.bom(self.fg, [{"item_id": resin, "qty": 1}])
        sc = self.svc.create_subcontract_order(*self.ctx, {"vendor_id": self.vendor, "item_id": self.fg, "qty": 15, "rate": 1}, self.maker)
        mat = sc["materials"][0]["id"]
        self.svc.send_materials(*self.ctx, sc["id"], {"lines": [{"material_id": mat, "qty": 10, "batch_no": "R1"}, {"material_id": mat, "qty": 5, "batch_no": "R2"}]}, self.maker)
        done = self.svc.receive_subcontract(*self.ctx, sc["id"], {"qty_good": 12}, self.maker)
        self.assertEqual([(x["batch_no"], x["qty"]) for x in done["challans"][-1]["lines"] if x["sku"] == "RESIN"], [("R1", 10.0), ("R2", 2.0)])

    def test_outside_operation_charges_the_work_order(self) -> None:
        wc = self.center()
        rt = self.routing({"seq": 10, "name": "Cut", "work_center_id": wc, "run_minutes": 1}, {"seq": 20, "name": "Plate", "is_subcontract": True, "subcontract_rate": 12})
        self.bom(self.fg, [{"item_id": self.raw, "qty": 1}], routing_id=rt)
        wo = self.order(self.fg, 10)
        cut, plate = wo["job_cards"]
        self.assertEqual([o["id"] for o in self.svc.list_outside_operations(*self.ctx)], [plate["id"]])
        sc = self.svc.create_subcontract_order(*self.ctx, {"vendor_id": self.vendor, "job_card_id": plate["id"]}, self.maker)
        with self.assertRaisesRegex(ValueError, "Only 0"):
            self.svc.receive_subcontract(*self.ctx, sc["id"], {"qty_good": 10}, self.maker)
        self.svc.issue_materials(*self.ctx, wo["id"], {}, self.maker)
        self.svc.report_job_card(*self.ctx, cut["id"], {"minutes": 10, "qty_good": 10, "complete": True}, self.maker)
        self.svc.receive_subcontract(*self.ctx, sc["id"], {"qty_good": 10}, self.maker)
        done = self.svc.receive_production(*self.ctx, wo["id"], {"qty_good": 10}, self.maker)
        self.assertEqual((done["status"], done["act_subcontract"], done["wip_value"], self.gl("2010")), ("completed", 120.0, 0.0, 120.0))
        self.assert_books_match()


class TestManufacturingApi(ManufacturingCase):
    def call(self, user_id, method, path, body=None):
        import json
        token = self.app.auth.issue_jwt(self.app.auth.get_user(self.tid, user_id))
        status, _, raw = self.app.handle_api(method, "/api/v1/manufacturing" + path, {}, {"Authorization": f"Bearer {token}"}, body)
        return status, json.loads(raw)

    def test_sample_data_and_operator_permissions(self) -> None:
        self.assertEqual(self.call(self.maker, "POST", "/sample-data", {})[0], 200)
        self.assertEqual(self.call(self.maker, "POST", "/sample-data", {})[0], 400)
        self.assert_books_match()
        operator = self.app.auth.create_user(self.tid, "op@x.in", "Op", "Password1", ["MachineOperator"])["id"]
        self.assertEqual(self.call(operator, "GET", "/work-orders")[0], 403)
        status, body = self.call(operator, "GET", "/job-cards")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["job_cards"]), 5)
        self.assertNotIn("subcontract_rate", body["job_cards"][0])

    def test_bad_input_is_a_400_not_a_crash(self) -> None:
        for path, body in (("/work-orders", {}), ("/work-orders", {"item_id": self.fg, "qty": "abc"}), ("/work-orders", {"item_id": self.fg, "qty": "NaN"}),
                           ("/shifts", {"code": "S", "name": "S", "start_time": "9am", "end_time": "17:00"}), ("/boms", {"item_id": self.fg, "lines": [{"item_id": self.raw, "qty": -1}]})):
            self.assertEqual(self.call(self.maker, "POST", path, body)[0], 400, (path, body))


if __name__ == "__main__":
    unittest.main()
