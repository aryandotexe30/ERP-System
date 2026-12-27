"""Acceptance checks for the open requests in FROM_CLAUDE.md.

Run from the root of an erp-core checkout:
    PYTHONPATH=. python3 /path/to/check_core.py -v
Set CHECK_PG_URL to an empty PostgreSQL database to include the PostgreSQL check.
"""
from __future__ import annotations

import os
import tempfile
import threading
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class CoreChecks(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.app = ERPApplication(AppConfig.from_env(db_path=os.path.join(self.tmp.name, "t.db"), storage_dir=os.path.join(self.tmp.name, "s")))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.inv = self.app.services["inventory"]
        self.fin = self.app.services["finance"]
        self.wh = self.inv.ensure_default_warehouses(self.tid, self.cid)["MAIN"]["id"]
        self.fin.ensure_default_coa(self.tid, self.cid)

    def tearDown(self) -> None:
        self.app.db.close()
        self.tmp.cleanup()

    def _move(self, item, qty, **kw):
        return self.inv.record_stock_movement(self.tid, self.cid, item["id"], self.wh, qty, **kw)

    def _layers(self, method, expected):
        it = self.inv.create_item(self.tid, self.cid, f"L-{method}", "Layered", valuation_method=method)
        self._move(it, 10, unit_cost=100, movement_type="grn")
        self._move(it, 10, unit_cost=200, movement_type="grn")
        costs = [float(self._move(it, -10, movement_type="sale")["unit_cost"]) for _ in range(2)]
        self.assertEqual(costs, expected)
        bal = self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.wh)
        self.assertEqual((bal["on_hand"], bal["stock_value"]), (0.0, 0.0))

    def test_R1_postgres_boots_and_posts(self) -> None:
        url = os.environ.get("CHECK_PG_URL")
        if not url:
            self.skipTest("CHECK_PG_URL not set")
        app = ERPApplication(AppConfig.from_env(db_backend="postgres", database_url=url))
        try:
            app.seed_demo_data()
            tid = app.tenancy.ensure_default_tenant()["id"]
            self.assertTrue(app.audit.verify_chain(tid)["valid"])
        finally:
            app.db.close()

    def test_R2_concurrent_posting(self) -> None:
        errors = []

        def post(n):
            for i in range(10):
                try:
                    j = self.fin.post_journal_entry(self.tid, self.cid, [{"account_code": "1010", "debit": 1, "credit": 0}, {"account_code": "4000", "debit": 0, "credit": 1}], f"t{n}-{i}")
                    self.app.audit.log(self.tid, "system", "check.posted", "journal", j["id"])
                except Exception as exc:  # noqa: BLE001
                    errors.append(repr(exc))

        ts = [threading.Thread(target=post, args=(n,)) for n in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        nos = [r["journal_no"] for r in self.app.db.fetchall("SELECT journal_no FROM fin_journals WHERE tenant_id = ?", (self.tid,))]
        chain = self.app.audit.verify_chain(self.tid)
        self.assertEqual((errors[:2], len(nos) - len(set(nos)), chain["valid"]), ([], 0, True), "(errors, duplicate journal numbers, audit chain valid)")

    def test_R3_fifo_consumes_layers(self) -> None:
        self._layers("FIFO", [100.0, 200.0])

    def test_R3_lifo_consumes_layers(self) -> None:
        self._layers("LIFO", [200.0, 100.0])

    def test_R4_quarantined_stock_is_not_available(self) -> None:
        it = self.inv.create_item(self.tid, self.cid, "Q-1", "Batched", track_batch=True)
        self._move(it, 10, unit_cost=5, movement_type="grn", batch_no="B1")
        self.inv.quarantine_batch(self.tid, self.cid, it["id"], "B1", "failed QC")
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.wh)["available"], 0.0)

    def test_R4_quarantined_stock_needs_batch_to_issue(self) -> None:
        it = self.inv.create_item(self.tid, self.cid, "Q-2", "Batched", track_batch=True)
        self._move(it, 10, unit_cost=5, movement_type="grn", batch_no="B1")
        self.inv.quarantine_batch(self.tid, self.cid, it["id"], "B1", "failed QC")
        with self.assertRaises(ValueError):
            self._move(it, -1, movement_type="sale")

    def test_R5_small_unit_costs(self) -> None:
        it = self.inv.create_item(self.tid, self.cid, "W-1", "Washer")
        self._move(it, 1000, unit_cost=0.004, movement_type="grn")
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.wh)["stock_value"], 4.0)
        self.assertEqual(abs(float(self._move(it, -500, movement_type="sale")["total_value"])), 2.0)

    def test_R6_failed_delivery_leaves_nothing_behind(self) -> None:
        sales = self.app.services["sales"]
        it = self.inv.create_item(self.tid, self.cid, "D-1", "Widget")
        self._move(it, 5, unit_cost=10, movement_type="grn")
        cust = sales.create_customer(self.tid, self.cid, "CHK1", "Check Customer")
        so = sales.create_sales_order(self.tid, self.cid, cust["id"], [{"item_id": it["id"], "qty": 2, "unit_price": 50}], warehouse_id=self.wh)
        real = self.fin.post_journal_entry

        def broken(*a, **k):
            raise RuntimeError("injected failure")

        self.fin.post_journal_entry = broken
        try:
            with self.assertRaises(RuntimeError):
                sales.deliver_and_invoice(self.tid, self.cid, so["id"], self.wh)
        finally:
            self.fin.post_journal_entry = real
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.wh)["on_hand"], 5.0)
        self.assertEqual(self.app.db.fetchone("SELECT COUNT(*) AS c FROM fin_ar_invoices")["c"], 0)

    def test_R7_concurrent_buyers_cannot_oversell(self) -> None:
        it = self.inv.create_item(self.tid, self.cid, "O-1", "Scarce")
        self._move(it, 5, unit_cost=10, movement_type="grn")
        sold = []

        def buy():
            try:
                self._move(it, -1, movement_type="sale")
                sold.append(1)
            except ValueError:
                pass

        ts = [threading.Thread(target=buy) for _ in range(12)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(sold), 5)

    def test_R8_no_locally_generated_irn(self) -> None:
        inv = self.fin.create_ar_invoice(self.tid, self.cid, "c1", "Cust", [{"description": "x", "qty": 1, "unit_price": 10, "tax_rate": 18}])
        self.assertFalse(inv.get("irn"))


if __name__ == "__main__":
    unittest.main()
