from __future__ import annotations

import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class TestBIAnalyticsAI(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.app.seed_demo_data()
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.bi = self.app.services["bi"]
        self.fin = self.app.services["finance"]

    def tearDown(self) -> None:
        self.app.db.close()

    def test_cockpit_reports_ocr_forecast_anomalies_and_copilot(self) -> None:
        cockpit = self.bi.get_cockpit(self.tid, self.cid, "ceo")
        self.assertTrue(cockpit["kpis"]["books_balanced"])
        self.assertGreater(cockpit["kpis"]["revenue"], 0)

        rpt = self.bi.run_report(self.tid, self.cid, "ar_invoices", group_by="status", export_format="json")
        self.assertGreaterEqual(rpt["row_count"], 1)
        csv_rpt = self.bi.run_report(self.tid, self.cid, "ar_invoices", export_format="csv")
        self.assertIn("invoice_no", csv_rpt["csv"])

        ocr = self.bi.ocr_extract_invoice("Acme Steel Pvt Ltd\nGSTIN: 27AABCU9603R1ZM\nInvoice No: INV-2026-88\nDate: 2026-12-01\nGST: 1,800.00\nGrand Total: 11,800.00")
        self.assertEqual(ocr["extracted"]["gstin"], "27AABCU9603R1ZM")
        self.assertEqual(ocr["extracted"]["grand_total"], 11800.0)

        fc = self.bi.forecast_series([100, 120, 140], periods=2)
        self.assertEqual(fc["trend"], "growing")
        self.assertEqual(fc["forecast"], [160.0, 180.0])

        # Add duplicate vendor bill to trigger anomaly
        self.fin.create_ap_bill(self.tid, self.cid, "v1", "Dup Vendor", [{"description": "Fee", "qty": 1, "unit_cost": 1000, "tax_rate": 0}], vendor_invoice_no="DUP-99")
        self.fin.create_ap_bill(self.tid, self.cid, "v1", "Dup Vendor", [{"description": "Fee", "qty": 1, "unit_cost": 1000, "tax_rate": 0}], vendor_invoice_no="DUP-99")
        anoms = self.bi.detect_anomalies(self.tid, self.cid)
        self.assertTrue(any(a["category"] == "duplicate_bill" for a in anoms))
        self.assertTrue(any(a["category"] == "overdue_ar" for a in anoms))

        self.assertEqual(self.bi.copilot_query(self.tid, self.cid, "Show overdue invoices")["intent"], "ar_overdue")
        self.assertEqual(self.bi.copilot_query(self.tid, self.cid, "What is our GST summary?")["intent"], "gst_summary")
        self.assertEqual(self.bi.copilot_query(self.tid, self.cid, "Show low stock items")["intent"], "low_stock")
        self.assertEqual(self.bi.copilot_query(self.tid, self.cid, "Show profit and loss")["intent"], "financial_statements")


if __name__ == "__main__":
    unittest.main()
