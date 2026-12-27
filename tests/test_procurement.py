from __future__ import annotations

import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class TestProcurement(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.inv = self.app.services["inventory"]
        self.proc = self.app.services["procurement"]
        self.fin = self.app.services["finance"]
        self.wh = self.inv.ensure_default_warehouses(self.tid, self.cid)["MAIN"]["id"]

    def tearDown(self) -> None:
        self.app.db.close()

    def test_procure_to_pay_3way_match_and_landed_cost(self) -> None:
        it = self.inv.create_item(self.tid, self.cid, "RAW-STEEL", "Steel Rod", standard_cost=500, reorder_level=10)
        pr = self.proc.auto_generate_reorder_requisition(self.tid, self.cid)
        self.assertIsNotNone(pr)

        v1 = self.proc.create_vendor(self.tid, self.cid, "V1", "Vendor One")
        v2 = self.proc.create_vendor(self.tid, self.cid, "V2", "Vendor Two")
        rfq = self.proc.create_rfq(self.tid, self.cid, "Steel Sourcing", [{"item_id": it["id"], "qty": 20}])
        self.proc.submit_rfq_quote(self.tid, rfq["id"], v1["id"], 10000, freight_cost=1200)
        self.proc.submit_rfq_quote(self.tid, rfq["id"], v2["id"], 10200, freight_cost=300)
        comp = self.proc.compare_rfq_quotes(self.tid, rfq["id"])
        self.assertEqual(comp[0]["vendor_id"], v2["id"])  # lower landed total

        po = self.proc.create_po(self.tid, self.cid, v2["id"], [{"item_id": it["id"], "qty": 20, "unit_cost": 500, "tax_rate": 18}])
        grn = self.proc.receive_grn(self.tid, self.cid, po["id"], self.wh, [{"item_id": it["id"], "qty_received": 20}])
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.wh)["on_hand"], 20.0)

        lc = self.proc.apply_landed_cost(self.tid, self.cid, grn["id"], freight_cost=600, customs_duty=400, hs_code="7214")
        self.assertEqual(lc["total_landed_cost"], 1000.0)

        bill = self.proc.create_3way_matched_bill(self.tid, self.cid, grn["id"], vendor_invoice_no="V2-101")
        self.assertEqual(bill["match_status"], "3way_matched")
        self.assertTrue(self.fin.trial_balance(self.tid, self.cid)["balanced"])


if __name__ == "__main__":
    unittest.main()
