from __future__ import annotations

import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class TestSalesCRMPOS(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.inv = self.app.services["inventory"]
        self.sales = self.app.services["sales"]
        self.fin = self.app.services["finance"]
        self.wh = self.inv.ensure_default_warehouses(self.tid, self.cid)["MAIN"]["id"]

    def tearDown(self) -> None:
        self.app.db.close()

    def test_crm_order_to_cash_credit_hold_rma_and_offline_pos(self) -> None:
        it = self.inv.create_item(self.tid, self.cid, "PROD-1", "Widget Pro", standard_cost=100, selling_price=250)
        self.inv.record_stock_movement(self.tid, self.cid, it["id"], self.wh, 50, unit_cost=100, movement_type="opening")

        lead = self.sales.create_lead(self.tid, self.cid, "Rohan", "BuildCo", "r@build.co", "9999999999", "web", 200000)
        self.assertGreaterEqual(lead["score"], 90)
        self.sales.convert_lead_to_opportunity(self.tid, self.cid, lead["id"])
        self.assertEqual(len(self.sales.pipeline_kanban(self.tid, self.cid)["qualification"]), 1)

        cust = self.sales.create_customer(self.tid, self.cid, "C1", "Apex Traders", credit_limit=5000)
        with self.assertRaises(ValueError):
            self.sales.create_sales_order(self.tid, self.cid, cust["id"], [{"item_id": it["id"], "qty": 30}], warehouse_id=self.wh)

        so = self.sales.create_sales_order(self.tid, self.cid, cust["id"], [{"item_id": it["id"], "qty": 10}], warehouse_id=self.wh)
        res = self.sales.deliver_and_invoice(self.tid, self.cid, so["id"], self.wh, "Delhivery", "DLV-1")
        self.assertEqual(res["cogs_amount"], 1000.0)
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.wh)["on_hand"], 40.0)

        rma = self.sales.process_rma(self.tid, self.cid, cust["id"], it["id"], self.wh, 2, 250, "Damaged box", so["id"])
        self.assertIsNotNone(rma["credit_note_id"])
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.wh)["on_hand"], 42.0)

        # Idempotent offline POS sync
        shift = self.sales.open_pos_shift(self.tid, self.cid, "TERM-1", "cashier_1", 1000)
        batch = [{"client_txn_id": "OFF-101", "shift_id": shift["id"], "customer_id": cust["id"], "items": [{"item_id": it["id"], "qty": 2, "unit_price": 250, "tax_rate": 18}], "payments": [{"mode": "cash", "amount": 590}]}]
        sync1 = self.sales.sync_pos_batch(self.tid, self.cid, self.wh, batch)
        sync2 = self.sales.sync_pos_batch(self.tid, self.cid, self.wh, batch)
        self.assertEqual(sync1["synced_count"], 1)
        self.assertEqual(sync2["synced_count"], 0)
        self.assertEqual(sync2["skipped_duplicates"], ["OFF-101"])
        closed = self.sales.close_pos_shift(self.tid, shift["id"], 1590)
        self.assertEqual(closed["variance_cash"], "0.00")
        self.assertIn("MSME ERP POS", self.sales.render_thermal_receipt_html(self.tid, sync1["orders"][0]["id"]))
        self.assertTrue(self.fin.trial_balance(self.tid, self.cid)["balanced"])


if __name__ == "__main__":
    unittest.main()
