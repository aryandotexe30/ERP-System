from __future__ import annotations

import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class TestFinance(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.fin = self.app.services["finance"]

    def tearDown(self) -> None:
        self.app.db.close()

    def test_double_entry_enforcement_and_period_lock(self) -> None:
        self.fin.ensure_default_coa(self.tid, self.cid)
        with self.assertRaises(ValueError):
            self.fin.post_journal_entry(
                self.tid, self.cid,
                [{"account_code": "1010", "debit": 100, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": 90}],
                "Unbalanced",
            )
        self.fin.lock_period(self.tid, self.cid, "2026-03-31", "FY Closed")
        with self.assertRaises(ValueError):
            self.fin.post_journal_entry(
                self.tid, self.cid,
                [{"account_code": "1010", "debit": 100, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": 100}],
                "Closed Period", entry_date="2026-03-15",
            )

    def test_ar_gst_split_ap_tds_depreciation_and_statements(self) -> None:
        self.fin.post_journal_entry(
            self.tid, self.cid,
            [{"account_code": "1010", "debit": 500000, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": 500000}],
            "Capital",
        )
        # Intra-state -> CGST + SGST
        inv1 = self.fin.create_ar_invoice(
            self.tid, self.cid, "c1", "Local Cust",
            [{"description": "Pump", "qty": 2, "unit_price": 10000, "tax_rate": 18}],
            company_state="27", place_of_supply="27",
        )
        self.assertEqual(inv1["cgst_total"], "1800.00")
        self.assertEqual(inv1["sgst_total"], "1800.00")
        self.assertEqual(inv1["igst_total"], "0.00")

        # Inter-state -> IGST
        inv2 = self.fin.create_ar_invoice(
            self.tid, self.cid, "c2", "Outstation Cust",
            [{"description": "Motor", "qty": 1, "unit_price": 20000, "tax_rate": 18}],
            company_state="27", place_of_supply="29",
        )
        self.assertEqual(inv2["igst_total"], "3600.00")

        # AP Bill with TDS
        bill = self.fin.create_ap_bill(
            self.tid, self.cid, "v1", "Steel Vendor",
            [{"description": "Raw Steel", "qty": 1, "unit_cost": 10000, "tax_rate": 18}],
            po_id="po1", grn_id="grn1", tds_rate=2.0,
        )
        self.assertEqual(bill["match_status"], "3way_matched")
        self.assertEqual(bill["tds_amount"], "200.00")

        # Payment & bank reconcile
        self.fin.record_payment(self.tid, self.cid, "inbound", "customer", "c1", 23600, invoice_id=inv1["id"])
        bnk = self.fin.create_bank_account(self.tid, self.cid, "HDFC", "123456")
        rec = self.fin.import_and_reconcile_statements(self.tid, self.cid, bnk["id"], [{"amount": 23600, "description": "UPI"}, {"amount": -500, "description": "Bank Charge"}])
        self.assertEqual(rec["matched"], 1)
        self.assertEqual(rec["unmatched"], 1)

        # Fixed asset SLM depreciation
        asset = self.fin.create_fixed_asset(self.tid, self.cid, "MCH-1", "Lathe", "Machinery", "2026-04-01", 110000, 10000, 5, "SLM")
        dep = self.fin.run_depreciation(self.tid, self.cid, asset["id"])
        self.assertEqual(dep["depreciation_amount"], 20000.0)

        gst = self.fin.get_gst_summary(self.tid, self.cid)
        self.assertEqual(gst["gstr3b_net_payable"], 5400.0)

        stmts = self.fin.financial_statements(self.tid, self.cid)
        self.assertTrue(stmts["trial_balance_balanced"])
        self.assertTrue(stmts["balance_sheet"]["balanced"])


if __name__ == "__main__":
    unittest.main()
