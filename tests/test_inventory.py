from __future__ import annotations

import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class TestInventory(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.inv = self.app.services["inventory"]
        self.whs = self.inv.ensure_default_warehouses(self.tid, self.cid)
        self.main = self.whs["MAIN"]["id"]
        self.transit = self.whs["TRANSIT"]["id"]

    def tearDown(self) -> None:
        self.app.db.close()

    def test_fifo_batch_quarantine_reservation_transfer_and_cycle_count(self) -> None:
        self.inv.set_uom_conversion(self.tid, "BOX", "PCS", 12)
        self.assertEqual(self.inv.convert_uom(self.tid, 2, "BOX", "PCS"), 24.0)

        item = self.inv.create_item(self.tid, self.cid, "SKU-1", "Bolt M8", valuation_method="FIFO", reorder_level=5, track_batch=True, track_serial=True)
        self.inv.record_stock_movement(self.tid, self.cid, item["id"], self.main, 10, unit_cost=100, movement_type="grn", batch_no="B1", serial_no="S1", expiry_date="2027-01-01")
        self.inv.record_stock_movement(self.tid, self.cid, item["id"], self.main, 10, unit_cost=200, movement_type="grn", batch_no="B2", expiry_date="2026-06-01")

        # FEFO pick list chooses earlier expiry batch B2
        pick = self.inv.create_pick_list(self.tid, self.cid, self.main, [{"item_id": item["id"], "qty": 2}])
        self.assertEqual(pick["items"][0]["suggested_batch"], "B2")

        # FIFO issue uses cost 100 first (batch B1)
        issue = self.inv.record_stock_movement(self.tid, self.cid, item["id"], self.main, -5, movement_type="sale", batch_no="B1")
        self.assertEqual(float(issue["unit_cost"]), 100.0)

        # Quarantine blocks issuing batch B1 and removes its remaining 5 units from available ATP
        self.inv.quarantine_batch(self.tid, self.cid, item["id"], "B1", "Failed hardness test")
        with self.assertRaises(ValueError):
            self.inv.record_stock_movement(self.tid, self.cid, item["id"], self.main, -1, movement_type="sale", batch_no="B1")
        # Unbatched issue of batch-tracked item is rejected
        with self.assertRaises(ValueError):
            self.inv.record_stock_movement(self.tid, self.cid, item["id"], self.main, -1, movement_type="sale")
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, item["id"], self.main)["available"], 10.0)

        # Reservation reduces ATP (only 10 non-quarantined units in B2 are available)
        res = self.inv.reserve_stock(self.tid, self.cid, item["id"], self.main, 5, "sales_order", "so_1")
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, item["id"], self.main)["available"], 5.0)
        self.inv.release_reservation(self.tid, res["id"])
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, item["id"], self.main)["available"], 10.0)

        # Transfer & cycle count
        self.inv.transfer_stock(self.tid, self.cid, item["id"], self.main, self.transit, 3)
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, item["id"], self.main)["on_hand"], 12.0)
        cc = self.inv.post_cycle_count(self.tid, self.cid, self.main, item["id"], 10)
        self.assertEqual(float(cc["variance_qty"]), -2.0)
        self.assertIsNotNone(cc["journal_id"])


if __name__ == "__main__":
    unittest.main()
