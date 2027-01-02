from __future__ import annotations

import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class FlowCase(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.k = (self.tid, self.cid)
        s = self.app.services
        self.inv, self.fin, self.sales, self.proc = s["inventory"], s["finance"], s["sales"], s["procurement"]
        self.whs = self.inv.ensure_default_warehouses(*self.k)
        self.wh = self.whs["MAIN"]["id"]
        self.item = self.inv.create_item(*self.k, "GEAR", "Gear Wheel", tax_rate=5, hsn_sac="8483", selling_price=200)["id"]
        self.vendor = self.proc.create_vendor(*self.k, "V1", "Vendor", payment_terms_days=45)["id"]
        self.cust = self.sales.create_customer(*self.k, "C1", "Customer", state_code="29", payment_terms_days=10)["id"]

    def tearDown(self) -> None:
        # Whatever a test did, the books balance and the stock account equals the value of the stock
        self.assertTrue(self.fin.trial_balance(*self.k)["balanced"])
        held = sum(float(r["total_value"]) for r in self.app.db.fetchall("SELECT total_value FROM inv_stock_ledger"))
        self.assertAlmostEqual(self.balance("1200"), held, places=2)
        self.app.db.close()

    def balance(self, code):
        return float(self.fin.get_account_balance(*self.k, code)["balance"])

    def buy(self, qty, cost, **line):
        po = self.proc.create_po(*self.k, self.vendor, [{"item_id": self.item, "qty": qty, "unit_cost": cost, "tax_rate": 5}])
        return po, self.proc.receive_grn(*self.k, po["id"], self.wh, [{"item_id": self.item, "qty_received": qty, **line}])

    def order(self, qty, **kw):
        return self.sales.create_sales_order(*self.k, self.cust, [{"item_id": self.item, "qty": qty, "unit_price": 200}], warehouse_id=self.wh, **kw)

    def bill(self, txn, qty, **kw):
        return {"client_txn_id": txn, "items": [{"item_id": self.item, "qty": qty, "unit_price": 200}], **kw}


class TestStock(FlowCase):
    def test_stock_in_one_warehouse_and_clear_shortage(self) -> None:
        shop = self.inv.create_warehouse(*self.k, "SHOP", "Station Road Shop")["id"]
        self.buy(5, 100)
        stock = lambda wh: next(i["available"] for i in self.inv.list_items(*self.k, wh) if i["id"] == self.item)
        self.assertEqual((stock(None), stock(self.wh), stock(shop)), (5, 5, 0))
        with self.assertRaisesRegex(ValueError, "^Only 0 PCS of Gear Wheel in Station Road Shop, 2 needed$"):
            self.inv.record_stock_movement(*self.k, self.item, shop, -2, movement_type="sale")
        self.order(4, reserve_stock=True)
        with self.assertRaisesRegex(ValueError, r"^Only 1 PCS of Gear Wheel free in .*\(4 set aside for orders\), 2\.5 needed$"):
            self.inv.reserve_stock(*self.k, self.item, self.wh, 2.5, "test", "t1")


class TestPurchases(FlowCase):
    def test_approval_releases_or_refuses_the_order(self) -> None:
        owner = self.app.auth.create_user(self.tid, "o@t.t", "Owner", "Owner@12345", roles=["Admin"])["id"]
        buyer = self.app.auth.create_user(self.tid, "b@t.t", "Buyer", "Buyer@12345", roles=["ProcurementManager"])["id"]
        for decision, status in (("approved", "approved"), ("rejected", "rejected")):
            po = self.proc.create_po(*self.k, self.vendor, [{"item_id": self.item, "qty": 1000, "unit_cost": 100}], actor_id=buyer)
            self.assertEqual(po["status"], "pending_approval")
            self.app.approvals.decide(self.tid, po["approval_request_id"], owner, decision)
            self.assertEqual(self.proc.get_po(self.tid, po["id"])["status"], status)
        with self.assertRaises(ValueError):
            self.proc.receive_grn(*self.k, po["id"], self.wh, [{"item_id": self.item, "qty_received": 1}])
        own = self.proc.create_po(*self.k, self.vendor, [{"item_id": self.item, "qty": 1000, "unit_cost": 100}], actor_id=owner)
        self.assertEqual(own["status"], "approved")

    def test_freight_added_late_is_shared_with_goods_already_sold(self) -> None:
        _, grn = self.buy(10, 100)
        self.sales.deliver_and_invoice(*self.k, self.order(4)["id"], self.wh)
        self.proc.apply_landed_cost(*self.k, grn["id"], freight_cost=100)
        self.assertEqual((self.balance("1200"), self.balance("5000")), (660, 440))
        shop = self.inv.create_warehouse(*self.k, "SHOP", "Shop")["id"]
        self.inv.transfer_stock(*self.k, self.item, self.wh, shop, 6)
        self.proc.apply_landed_cost(*self.k, grn["id"], freight_cost=10)
        self.assertEqual((self.balance("1200"), self.balance("5000")), (666, 444))
        self.sales.sync_pos_batch(*self.k, shop, [self.bill("last", 6)])
        cost = self.balance("5000")
        self.proc.apply_landed_cost(*self.k, grn["id"], freight_cost=50)
        self.assertEqual(self.balance("5000"), cost + 50)
        self.assertEqual(sum(float(r["total_value"]) for r in self.app.db.fetchall("SELECT total_value FROM inv_stock_ledger")), 0)

    def test_goods_sent_back_reverse_stock_gst_and_debt(self) -> None:
        _, grn = self.buy(10, 100)
        self.proc.create_3way_matched_bill(*self.k, grn["id"], "R-1")
        back = {"warehouse_id": self.wh, "vendor_id": self.vendor, "item_id": self.item, "grn_id": grn["id"], "reason": "Bent"}
        self.assertEqual((self.balance("1300"), self.balance("2000")), (50, 1050))
        self.proc.create_purchase_return(*self.k, qty=2, **back)
        self.assertEqual((self.balance("1200"), self.balance("1300"), self.balance("2000")), (800, 40, 840))
        with self.assertRaisesRegex(ValueError, "Only 8 PCS of Gear Wheel"):
            self.proc.create_purchase_return(*self.k, qty=9, **back)
        listed = self.proc.list_purchase_returns(*self.k)[0]
        self.assertEqual((listed["vendor_name"], listed["item_name"], listed["grand_total"]), ("Vendor", "Gear Wheel", "210.00"))

    def test_part_receipts_and_bills(self) -> None:
        po = self.proc.create_po(*self.k, self.vendor, [{"item_id": self.item, "qty": 10, "unit_cost": 100, "tax_rate": 5}])
        line = {"item_id": self.item, "qty_received": 6}
        first = self.proc.receive_grn(*self.k, po["id"], self.wh, [line])
        bill = self.proc.create_3way_matched_bill(*self.k, first["id"], "A-1")
        self.assertEqual(bill["lines"][0]["hsn_sac"], "8483")
        self.assertEqual(self.proc.get_po(self.tid, po["id"])["status"], "partial_received")
        second = self.proc.receive_grn(*self.k, po["id"], self.wh, [{**line, "qty_received": 4}])
        with self.assertRaisesRegex(ValueError, "already entered"):
            self.proc.create_3way_matched_bill(*self.k, second["id"], "a-1 ")
        self.proc.create_3way_matched_bill(*self.k, second["id"], "A-2")
        self.assertEqual(self.proc.get_po(self.tid, po["id"])["status"], "billed")
        self.assertEqual(self.balance("2010"), 0)

    def test_same_item_on_two_lines(self) -> None:
        po = self.proc.create_po(*self.k, self.vendor, [{"item_id": self.item, "qty": 10, "unit_cost": 100, "tax_rate": 5}, {"item_id": self.item, "qty": 10, "unit_cost": 90, "tax_rate": 18}])
        grn = self.proc.receive_grn(*self.k, po["id"], self.wh, [{"item_id": self.item, "qty_received": 15}])
        self.assertEqual([float(l["received_qty"]) for l in self.proc.get_po(self.tid, po["id"])["lines"]], [10, 5])
        bill = self.proc.create_3way_matched_bill(*self.k, grn["id"], "B-1")
        self.assertEqual(float(bill["grand_total"]), 1050 + 531)


class TestSales(FlowCase):
    def test_part_delivery(self) -> None:
        self.buy(10, 100)
        so = self.order(8)
        line = so["lines"][0]["id"]
        for bad in ({line: 9}, {line: -1}, {line: 0}, {"other": 1}):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.sales.deliver_and_invoice(*self.k, so["id"], self.wh, quantities=bad)
        first = self.sales.deliver_and_invoice(*self.k, so["id"], self.wh, quantities={line: 3})
        invoice = self.fin.get_ar_invoice(self.tid, first["invoice"]["id"])
        self.assertEqual((float(invoice["igst_total"]), invoice["lines"][0]["hsn_sac"]), (30.0, "8483"))
        self.assertEqual(self.sales.get_sales_order(self.tid, so["id"])["status"], "partial_delivered")
        balance = self.inv.get_stock_balance(*self.k, self.item, self.wh)
        self.assertEqual((balance["on_hand"], balance["reserved"]), (7.0, 5.0))
        self.sales.deliver_and_invoice(*self.k, so["id"], self.wh)
        self.assertEqual(self.sales.get_sales_order(self.tid, so["id"])["status"], "invoiced")
        self.assertEqual(self.inv.get_stock_balance(*self.k, self.item, self.wh)["reserved"], 0.0)

    def test_credit_limit_counts_open_orders(self) -> None:
        self.buy(50, 100)
        self.sales.update_customer(*self.k, self.cust, {"credit_limit": 3000})
        self.order(10)
        with self.assertRaisesRegex(ValueError, "credit limit"):
            self.order(10)

    def test_batches_are_combined_for_a_delivery(self) -> None:
        self.inv.update_item(*self.k, self.item, {"track_batch": True})
        self.buy(5, 100, batch_no="B1")
        self.buy(5, 120, batch_no="B2")
        res = self.sales.deliver_and_invoice(*self.k, self.order(8)["id"], self.wh)
        left = self.app.db.fetchall("SELECT batch_no, SUM(CAST(qty_delta AS REAL)) q FROM inv_stock_ledger GROUP BY batch_no ORDER BY batch_no")
        self.assertEqual([r["q"] for r in left], [0, 2])
        self.assertEqual(res["cogs_amount"], 880.0)

    def test_return_uses_the_original_sale(self) -> None:
        self.buy(20, 100)
        so = self.order(10)
        self.sales.deliver_and_invoice(*self.k, so["id"], self.wh)
        self.buy(10, 160)  # today's cost must not matter
        ret = self.sales.process_rma(*self.k, self.cust, self.item, self.wh, 4, order_id=so["id"])
        note = self.fin.get_ar_invoice(self.tid, ret["credit_note_id"])
        self.assertEqual((float(note["igst_total"]), float(note["grand_total"])), (40.0, 840.0))
        self.assertEqual(self.balance("5000"), 600.0)
        for qty, price in ((7, None), (0, None), (1, 250)):
            with self.subTest(qty=qty, price=price), self.assertRaises(ValueError):
                self.sales.process_rma(*self.k, self.cust, self.item, self.wh, qty, price, order_id=so["id"])

    def test_return_comes_off_the_unpaid_invoice(self) -> None:
        fin = self.app.services["finance"]
        self.inv.record_manual_movement(*self.k, self.item, self.wh, 10, unit_cost=60, movement_type="opening")
        so = self.sales.create_sales_order(*self.k, self.cust, [{"item_id": self.item, "qty": 5, "unit_price": 100}], warehouse_id=self.wh)
        inv = self.sales.deliver_and_invoice(*self.k, so["id"], self.wh)["invoice"]
        note = self.sales.process_rma(*self.k, self.cust, self.item, self.wh, 2, order_id=so["id"])["credit_note_id"]
        after = fin.get_ar_invoice(self.k[0], inv["id"])
        self.assertAlmostEqual(after["balance_due"], float(inv["grand_total"]) * 3 / 5, places=2)
        self.assertEqual(fin.get_ar_invoice(self.k[0], note)["balance_due"], 0)
        with self.assertRaises(ValueError):  # used up already
            fin.use_credit(*self.k, note, inv["id"])
        # Paid first, returned later: the credit waits for another invoice
        fin.record_payment(*self.k, "inbound", "customer", self.cust, after["balance_due"], invoice_id=inv["id"])
        waiting = self.sales.process_rma(*self.k, self.cust, self.item, self.wh, 1, order_id=so["id"])["credit_note_id"]
        other = self.sales.create_sales_order(*self.k, self.cust, [{"item_id": self.item, "qty": 1, "unit_price": 100}], warehouse_id=self.wh)
        bill = self.sales.deliver_and_invoice(*self.k, other["id"], self.wh)["invoice"]
        self.assertGreater(fin.get_ar_invoice(self.k[0], waiting)["balance_due"], 0)
        self.assertEqual(fin.use_credit(*self.k, waiting, bill["id"])["still_due"], 0)
        self.assertEqual(sum(fin.get_aging_report(*self.k, "ar")["buckets"].values()), fin.get_account_balance(*self.k, "1100")["balance"])

    def test_counter_bills_stand_alone(self) -> None:
        self.buy(10, 100)
        out = self.sales.sync_pos_batch(*self.k, self.wh, [self.bill("a", 2), self.bill("b", 99), self.bill("c", 1, payments=[{"mode": "cash", "amount": 500}]), self.bill("d", 1, payments=[])])
        self.assertEqual((out["synced_count"], [f["client_txn_id"] for f in out["failed"]]), (2, ["b", "d"]))
        self.assertEqual(self.balance("5000"), 300.0)
        self.assertEqual(self.balance("1000"), 630.0)  # 2 x 210 and 1 x 210, without the change given back
        back = self.sales.process_rma(*self.k, "walkin", self.item, self.wh, 1, invoice_id=out["orders"][0]["invoice_id"])
        self.assertEqual(float(self.fin.get_ar_invoice(self.tid, back["credit_note_id"])["cgst_total"]), 5.0)
        with self.assertRaises(ValueError):
            self.sales.process_rma(*self.k, "walkin", self.item, self.wh, 2, invoice_id=out["orders"][0]["invoice_id"])


if __name__ == "__main__":
    unittest.main()
