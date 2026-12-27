"""Acceptance checks for the business-flow requests (C and R13 to R17) in FROM_CLAUDE.md.

Run from the root of an erp-core checkout:
    PYTHONPATH=. python3 data/agent-sync/checks/check_flows.py -v
"""
from __future__ import annotations

import os
import tempfile
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class FlowChecks(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.app = ERPApplication(AppConfig.from_env(db_path=os.path.join(self.tmp.name, "t.db"), storage_dir=os.path.join(self.tmp.name, "s")))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.k = (self.tid, self.cid)
        s = self.app.services
        self.inv, self.fin = s["inventory"], s["finance"]
        self.sales, self.proc = s["sales"], s["procurement"]
        self.whs = self.inv.ensure_default_warehouses(*self.k)
        self.wh = self.whs["MAIN"]["id"]
        self.fin.ensure_default_coa(*self.k)
        self.item = self.inv.create_item(*self.k, "F-1", "Item", tax_rate=5)
        self.vendor = self.proc.create_vendor(*self.k, "V1", "Vendor")
        self.cust = self.sales.create_customer(*self.k, "C1", "Customer")

    def tearDown(self) -> None:
        self.app.db.close()
        self.tmp.cleanup()

    def _bal(self, code):
        return round(float(self.fin.get_account_balance(*self.k, code)["balance"]), 2)

    def _po(self, qty, cost):
        return self.proc.create_po(*self.k, self.vendor["id"], [{"item_id": self.item["id"], "qty": qty, "unit_cost": cost, "tax_rate": 5}])

    def _receive(self, po, qty):
        return self.proc.receive_grn(*self.k, po["id"], self.wh, [{"item_id": self.item["id"], "qty_received": qty}])

    def _so(self, qty):
        return self.sales.create_sales_order(*self.k, self.cust["id"], [{"item_id": self.item["id"], "qty": qty, "unit_price": 200, "tax_rate": 5}], warehouse_id=self.wh)

    def test_C1_approved_po_can_be_received(self) -> None:
        po = self._po(2000, 100)
        cfo = self.app.auth.create_user(self.tid, "cfo@check.test", "CFO", "Check@12345", roles=["CFO", "Admin"])
        req = self.app.approvals.list_pending(self.tid)[0]
        self.app.approvals.decide(self.tid, req["id"], cfo["id"], "approved")
        self.assertEqual(self.proc.get_po(self.tid, po["id"])["status"], "approved")
        self._receive(po, 1)

    def test_C2_pos_sale_posts_cost_of_goods(self) -> None:
        self._receive(self._po(10, 100), 10)
        before = self._bal("5000")
        self.sales.sync_pos_batch(*self.k, self.wh, [{"client_txn_id": "p1", "items": [{"item_id": self.item["id"], "qty": 5, "unit_price": 200, "tax_rate": 5}]}])
        self.assertEqual(round(self._bal("5000") - before, 2), 500.0)

    def _sold_order(self):
        self._receive(self._po(20, 100), 20)
        so = self._so(10)
        self.sales.deliver_and_invoice(*self.k, so["id"], self.wh)
        return so

    def test_C3_return_uses_original_tax(self) -> None:
        so = self._sold_order()
        r = self.sales.process_rma(*self.k, self.cust["id"], self.item["id"], self.wh, 2, 200, order_id=so["id"])
        self.assertEqual(float(self.fin.get_ar_invoice(self.tid, r["credit_note_id"])["grand_total"]), 420.0)

    def test_C3_return_reverses_cost(self) -> None:
        so = self._sold_order()
        before = self._bal("5000")
        self.sales.process_rma(*self.k, self.cust["id"], self.item["id"], self.wh, 2, 200, order_id=so["id"])
        self.assertEqual(round(before - self._bal("5000"), 2), 200.0)

    def test_C3_cannot_return_more_than_sold(self) -> None:
        so = self._sold_order()
        with self.assertRaises(ValueError):
            self.sales.process_rma(*self.k, self.cust["id"], self.item["id"], self.wh, 500, 200, order_id=so["id"])

    def test_C4_receipt_cannot_be_billed_twice(self) -> None:
        grn = self._receive(self._po(10, 100), 10)
        self.proc.create_3way_matched_bill(*self.k, grn["id"], "INV-1")
        with self.assertRaises(ValueError):
            self.proc.create_3way_matched_bill(*self.k, grn["id"], "INV-1")

    def test_C7_quantities_must_be_positive(self) -> None:
        for qty in (0, -5):
            with self.subTest(qty=qty, kind="sales order"), self.assertRaises(ValueError):
                self._so(qty)
            with self.subTest(qty=qty, kind="purchase order"), self.assertRaises(ValueError):
                self._po(qty, 100)

    def _batched(self):
        it = self.inv.create_item(*self.k, "B-1", "Batched", track_batch=True)
        for b in ("B1", "B2"):
            self.inv.record_stock_movement(*self.k, it["id"], self.wh, 5, unit_cost=1, movement_type="grn", batch_no=b)
        return it

    def test_R13_cannot_issue_more_than_the_batch_holds(self) -> None:
        it = self._batched()
        with self.assertRaises(ValueError):
            self.inv.record_stock_movement(*self.k, it["id"], self.wh, -8, movement_type="sale", batch_no="B1")

    def test_R15_release_batch(self) -> None:
        it = self._batched()
        self.inv.quarantine_batch(*self.k, it["id"], "B1", "hold")
        self.inv.release_batch(*self.k, it["id"], "B1", "passed re-check")
        self.assertEqual(self.inv.get_stock_balance(*self.k, it["id"], self.wh)["available"], 10.0)

    def test_R17_quarantine_warehouse_refuses_sales_and_reservations(self) -> None:
        q = self.whs["QUAR"]["id"]
        self.inv.record_stock_movement(*self.k, self.item["id"], q, 5, unit_cost=1, movement_type="transfer_in")
        with self.subTest("sale"), self.assertRaises(ValueError):
            self.inv.record_stock_movement(*self.k, self.item["id"], q, -1, movement_type="sale")
        with self.subTest("reserve"), self.assertRaises(ValueError):
            self.inv.reserve_stock(*self.k, self.item["id"], q, 1, "check", "1")
        self.inv.record_stock_movement(*self.k, self.item["id"], q, -1, movement_type="adjustment")
        self.inv.record_stock_movement(*self.k, self.item["id"], q, -1, movement_type="transfer_out")


if __name__ == "__main__":
    unittest.main()
