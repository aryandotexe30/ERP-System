from __future__ import annotations

import os
import tempfile
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.documents.india import rupees_in_words, validate_gstin


class DocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.app = ERPApplication(AppConfig.from_env(db_path=os.path.join(self.tmp.name, "t.db"), storage_dir=os.path.join(self.tmp.name, "s")))
        self.app.seed_demo_data()
        self.app.db.execute("UPDATE core_users SET must_change_password = 0")  # the demo sign-ins ask for a new password first
        self.token = self.login("admin@msme-erp.local", "Admin@1234")

    def tearDown(self) -> None:
        self.app.db.close()
        self.tmp.cleanup()

    def login(self, email, password):
        return self.call("POST", "/api/v1/auth/login", {"email": email, "password": password}, token="")["access_token"]

    def call(self, method, path, body=None, expect=200, token=None):
        import json
        headers = {} if token == "" else {"Authorization": f"Bearer {token or self.token}"}
        status, _, raw = self.app.handle_api(method, path, {}, headers, body)
        data = json.loads(raw)
        self.assertEqual(status, expect, data)
        return data

    def customer(self, code):
        return next(c for c in self.call("GET", "/api/v1/sales/customers")["customers"] if c["code"] == code)

    def item(self, sku):
        return next(i for i in self.call("GET", "/api/v1/inventory/items")["items"] if i["sku"] == sku)

    # ── Words and GSTIN ──
    def test_amount_in_words(self) -> None:
        self.assertEqual(rupees_in_words(0), "Rupees Zero Only")
        self.assertEqual(rupees_in_words("1234567.50"), "Rupees Twelve Lakh Thirty Four Thousand Five Hundred Sixty Seven and Fifty Paise Only")
        self.assertEqual(rupees_in_words(100000000), "Rupees Ten Crore Only")
        self.assertEqual(rupees_in_words("0.05"), "Rupees Zero and Five Paise Only")

    def test_gstin_check(self) -> None:
        self.assertEqual(validate_gstin(" 27aabcu9603r1zn "), "27AABCU9603R1ZN")
        self.assertEqual(validate_gstin(""), "")
        for bad in ("27AABCU9603R1ZM", "99AABCU9603R1ZM", "27AABC"):
            with self.subTest(bad), self.assertRaises(ValueError):
                validate_gstin(bad)

    # ── Company details ──
    def test_company_profile(self) -> None:
        path = "/api/v1/core/company-profile"
        saved = self.call("PUT", path, {"name": "Test Pumps", "gstin": "", "state_code": "24", "bank_account_no": "0012", "phone": "98"})["profile"]
        self.assertEqual((saved["name"], saved["state"], saved["bank_account_no"], saved["city"]), ("Test Pumps", "Gujarat", "0012", "Pune"))
        self.assertIn("GSTIN", saved["missing"])
        self.call("PUT", path, {"gstin": "27AABCU9603R1ZM"}, 400)
        self.call("PUT", path, {"pincode": "12"}, 400)
        self.call("PUT", path, {"logo": "data:image/svg+xml;base64,AAAA"}, 400)
        self.call("PUT", path, {"name": "x"}, 403, self.login("sales@msme-erp.local", "Demo@1234"))

    # ── Printing ──
    def test_every_document_prints(self) -> None:
        invoice = next(i for i in self.call("GET", "/api/v1/finance/ar/invoices")["invoices"] if i["ref_type"] == "sales_order")
        doc = self.call("GET", f"/api/v1/documents/invoice/{invoice['id']}")
        self.assertEqual(doc["title"], "Tax Invoice")
        self.assertEqual(doc["lines"][0]["hsn"], "8413")
        self.assertEqual(doc["totals"]["grand"], 116112.0)
        self.assertEqual((doc["totals"]["cgst"], doc["totals"]["sgst"], doc["totals"]["igst"]), (8856.0, 8856.0, 0.0))
        self.assertEqual(doc["balance"], 56112.0)
        self.assertEqual(sum(s["tax"] for s in doc["tax_summary"]), doc["totals"]["tax"])
        challan = self.call("GET", "/api/v1/sales/deliveries")["deliveries"][0]
        self.assertEqual(challan["invoice_no"], invoice["invoice_no"])
        lines = self.call("GET", f"/api/v1/documents/challan/{challan['id']}")["lines"]
        self.assertEqual((lines[0]["qty"], lines[0]["batch"]), (12.0, "B-2026-01"))
        order = self.call("GET", "/api/v1/sales/orders")["orders"][0]
        self.call("GET", f"/api/v1/documents/sales_order/{order['id']}")
        po = self.call("GET", "/api/v1/procurement/purchase-orders")["purchase_orders"][0]
        self.assertEqual(self.call("GET", f"/api/v1/documents/purchase_order/{po['id']}")["totals"]["grand"], float(po["grand_total"]))
        grn = self.call("GET", "/api/v1/procurement/grns")["grns"][0]
        line = self.app.db.fetchone("SELECT * FROM proc_grn_lines WHERE grn_id = ?", (grn["id"],))
        sent = self.call("POST", "/api/v1/procurement/returns", {"vendor_id": grn["vendor_id"], "item_id": line["item_id"], "warehouse_id": grn["warehouse_id"], "qty": 1,
                                                                 "batch_no": line["batch_no"], "grn_id": grn["id"], "reason": "Damaged"})
        note = self.call("GET", f"/api/v1/documents/debit_note/{sent['debit_note_id']}")
        self.assertEqual((note["title"], note["lines"][0]["qty"]), ("Debit Note", 1.0))
        self.assertIn(["Goods receipt no.", grn["grn_no"], ""], note["meta"])
        for pay in self.call("GET", "/api/v1/finance/payments")["payments"]:
            slip = self.call("GET", f"/api/v1/documents/receipt/{pay['id']}")
            self.assertEqual(slip["title"], "Payment Receipt" if pay["direction"] == "inbound" else "Payment Voucher")
        self.call("GET", "/api/v1/documents/invoice/nope", expect=404)
        self.call("GET", f"/api/v1/documents/purchase_order/{po['id']}", expect=403, token=self.login("sales@msme-erp.local", "Demo@1234"))

    def test_quote_to_order(self) -> None:
        cust, item = self.customer("CUST-002"), self.item("VALVE-50")
        quote = self.call("POST", "/api/v1/sales/quotations", {"customer_id": cust["id"], "discount_pct": 10, "valid_until": "2027-01-31", "lines": [{"item_id": item["id"], "description": item["name"], "qty": 3, "unit_price": 1150, "tax_rate": 18}]})
        doc = self.call("GET", f"/api/v1/documents/quotation/{quote['id']}")
        self.assertTrue(doc["inter_state"])
        self.assertEqual(doc["totals"]["discount"], 345.0)
        self.assertEqual(doc["totals"]["grand"], float(quote["grand_total"]))
        order = self.call("POST", f"/api/v1/sales/quotations/{quote['id']}/convert", {})
        self.assertEqual(order["grand_total"], quote["grand_total"])
        self.assertEqual(self.call("GET", f"/api/v1/sales/quotations/{quote['id']}")["order_id"], order["id"])
        self.call("POST", f"/api/v1/sales/quotations/{quote['id']}/convert", {}, 400)

    def test_quote_with_unapproved_discount_cannot_convert(self) -> None:
        quote = self.call("POST", "/api/v1/sales/quotations", {"customer_id": self.customer("CUST-001")["id"], "discount_pct": 20, "lines": [{"item_id": self.item("VALVE-50")["id"], "qty": 1}]})
        self.assertEqual(self.call("GET", "/api/v1/sales/quotations")["quotations"][0]["approval_status"], "pending")
        self.call("POST", f"/api/v1/sales/quotations/{quote['id']}/convert", {}, 400)

    # ── Editing and switching off ──
    def test_edit_records(self) -> None:
        cust, item = self.customer("CUST-001"), self.item("VALVE-50")
        path = f"/api/v1/sales/customers/{cust['id']}"
        self.assertEqual(self.call("PATCH", path, {"billing_address": "Plot 4\nPune"})["name"], cust["name"])
        self.call("PATCH", path, {"code": "cust-002"}, 400)
        self.call("PATCH", path, {"id": "x"}, 400)
        self.call("PATCH", f"/api/v1/inventory/items/{item['id']}", {"uom": "KG"}, 400)
        self.assertEqual(self.call("PATCH", f"/api/v1/inventory/items/{item['id']}", {"uom": "PCS", "selling_price": 1200})["selling_price"], "1200.00")
        line = [{"item_id": item["id"], "qty": 1}]
        self.call("PATCH", f"/api/v1/inventory/items/{item['id']}", {"can_be_sold": False})
        self.call("POST", "/api/v1/sales/orders", {"customer_id": cust["id"], "lines": line}, 400)
        self.call("PATCH", f"/api/v1/inventory/items/{item['id']}", {"can_be_sold": True})
        self.call("PATCH", path, {"is_active": False})
        self.call("POST", "/api/v1/sales/orders", {"customer_id": cust["id"], "lines": line}, 400)
        vendor = self.call("GET", "/api/v1/procurement/vendors")["vendors"][0]
        self.call("PATCH", f"/api/v1/procurement/vendors/{vendor['id']}", {"is_active": False})
        self.call("POST", "/api/v1/procurement/purchase-orders", {"vendor_id": vendor["id"], "lines": [{"item_id": item["id"], "qty": 1, "unit_cost": 5}]}, 400)
        self.call("POST", "/api/v1/sales/customers", {"code": "CUST-001", "name": "Copy"}, 400)

    def test_cancel_order_frees_stock(self) -> None:
        cust, item = self.customer("CUST-001"), self.item("VALVE-50")
        wh = next(w for w in self.call("GET", "/api/v1/inventory/warehouses")["warehouses"] if w["code"] == "MAIN")
        order = self.call("POST", "/api/v1/sales/orders", {"customer_id": cust["id"], "warehouse_id": wh["id"], "lines": [{"item_id": item["id"], "qty": 5}]})
        self.assertEqual(self.item("VALVE-50")["available"], item["available"] - 5)
        self.call("POST", f"/api/v1/sales/orders/{order['id']}/cancel", {"reason": "duplicate"})
        self.assertEqual(self.item("VALVE-50")["available"], item["available"])
        self.call("POST", f"/api/v1/sales/orders/{order['id']}/deliver", {"warehouse_id": wh["id"]}, 400)

    def test_deal_stages(self) -> None:
        deal = self.call("GET", "/api/v1/crm/pipeline")["pipeline"]["qualification"][0]
        path = f"/api/v1/crm/opportunities/{deal['id']}"
        self.assertEqual(self.call("PATCH", path, {"stage": "won"})["probability_pct"], 100)
        self.call("PATCH", path, {"stage": "maybe"}, 400)


if __name__ == "__main__":
    unittest.main()
