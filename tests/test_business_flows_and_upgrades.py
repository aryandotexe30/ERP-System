from __future__ import annotations

import os
import tempfile
import unittest

from apps.api.app import ERPApplication
from packages.contracts.inventory_contract import InventoryContract
from packages.core.config import AppConfig
from packages.core.core_migrations import _migrate_core_002_hardening, _migrate_core_003_demo_pw_flag
from packages.core.db.sqlite_adapter import SQLiteAdapter
from packages.modules.finance.migrations import _migrate_fin_003_unique_journal_no
from packages.modules.inventory.migrations import _migrate_inv_003_backfill_layers_and_seq


class TestBusinessFlowsAndUpgrades(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AppConfig.from_env(
            db_path=os.path.join(self.tmp.name, "flows.db"),
            storage_dir=os.path.join(self.tmp.name, "storage"),
        )
        self.app = ERPApplication(self.cfg)
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.inv = self.app.services["inventory"]
        self.fin = self.app.services["finance"]
        self.proc = self.app.services["procurement"]
        self.sales = self.app.services["sales"]
        self.bi = self.app.services["bi"]
        self.whs = self.inv.ensure_default_warehouses(self.tid, self.cid)
        self.main = self.whs["MAIN"]["id"]
        self.quar = self.whs["QUAR"]["id"]
        self.scrap = self.whs["SCRAP"]["id"]
        self.fin.ensure_default_coa(self.tid, self.cid)

    def tearDown(self) -> None:
        self.app.db.close()
        self.tmp.cleanup()

    def test_R3_fifo_and_lifo_layers_after_upgrade(self) -> None:
        for method, expected_second_cost in (("FIFO", 200.0), ("LIFO", 100.0)):
            with self.subTest(method=method):
                it = self.inv.create_item(self.tid, self.cid, f"UPG-{method}", "Upgraded Item", valuation_method=method)
                self.inv.record_stock_movement(self.tid, self.cid, it["id"], self.main, 10, unit_cost=100, movement_type="grn")
                self.inv.record_stock_movement(self.tid, self.cid, it["id"], self.main, 10, unit_cost=200, movement_type="grn")
                self.inv.record_stock_movement(self.tid, self.cid, it["id"], self.main, -10, movement_type="sale")

                # Simulate pre-upgrade state from inv_002_layers_and_seq on legacy rows
                self.app.db.execute(
                    "UPDATE inv_stock_ledger SET seq = 0, remaining_qty = CASE WHEN CAST(qty_delta AS REAL) > 0 THEN qty_delta ELSE '0' END "
                    "WHERE tenant_id = ? AND item_id = ?",
                    (self.tid, it["id"]),
                )
                _migrate_inv_003_backfill_layers_and_seq(self.app.db)

                second = self.inv.record_stock_movement(self.tid, self.cid, it["id"], self.main, -10, movement_type="sale")
                self.assertEqual(float(second["unit_cost"]), expected_second_cost)
                bal = self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.main)
                self.assertEqual((bal["on_hand"], bal["stock_value"]), (0.0, 0.0))

    def test_R11_R12_R13_R14_R15_R16_R17_contracts_and_hooks(self) -> None:
        # R14: Contract methods exist on InventoryContract
        for name in ("list_warehouses", "create_warehouse", "convert_uom", "get_batch_balances", "release_batch"):
            self.assertTrue(hasattr(InventoryContract, name), f"Missing {name} on InventoryContract")

        # R11: Promised date on sales order lines
        it = self.inv.create_item(self.tid, self.cid, "ITM-R11", "Pump", hsn_sac="8413", tax_rate=12, track_batch=True)
        self.inv.record_stock_movement(self.tid, self.cid, it["id"], self.main, 20, unit_cost=100, movement_type="grn", batch_no="B1")
        cust = self.sales.create_customer(self.tid, self.cid, "C-R11", "Buyer Co")
        so = self.sales.create_sales_order(
            self.tid, self.cid, cust["id"],
            [{"item_id": it["id"], "qty": 5, "unit_price": 200, "tax_rate": 12, "promised_date": "2027-01-15"}],
            warehouse_id=self.main,
        )
        self.assertEqual(so["lines"][0]["promised_date"], "2027-01-15")

        # R12: Requisition linked to PO lines and converted when fully ordered
        pr = self.proc.create_requisition(self.tid, self.cid, [{"item_id": it["id"], "qty": 10}], requested_by="usr_1")
        self.assertEqual(pr["status"], "open")
        v = self.proc.create_vendor(self.tid, self.cid, "V-R12", "Supply Co")
        po1 = self.proc.create_po(self.tid, self.cid, v["id"], [{"item_id": it["id"], "qty": 4, "unit_cost": 100, "requisition_id": pr["id"]}])
        self.assertEqual(po1["lines"][0]["requisition_id"], pr["id"])
        self.assertEqual(self.proc.get_requisition(self.tid, pr["id"])["status"], "open")
        self.proc.create_po(self.tid, self.cid, v["id"], [{"item_id": it["id"], "qty": 6, "unit_cost": 100}], requisition_id=pr["id"])
        self.assertEqual(self.proc.get_requisition(self.tid, pr["id"])["status"], "converted")

        # R13 & R15: Batch balances, quarantine, release, audit trail
        self.inv.quarantine_batch(self.tid, self.cid, it["id"], "B1", "QC check")
        batches = self.inv.get_batch_balances(self.tid, self.cid, it["id"], self.main)
        self.assertEqual(batches[0]["batch_no"], "B1")
        self.assertEqual(batches[0]["status"], "quarantined")
        self.assertEqual(batches[0]["on_hand"], 20.0)

        # R17: Quarantined batch still allows transfer_out & adjustment in quarantine warehouse
        self.inv.transfer_stock(self.tid, self.cid, it["id"], self.main, self.quar, 5, batch_no="B1")
        self.inv.record_stock_movement(self.tid, self.cid, it["id"], self.quar, -1, movement_type="adjustment", batch_no="B1")
        self.inv.transfer_stock(self.tid, self.cid, it["id"], self.quar, self.main, 4, batch_no="B1")

        rel = self.inv.release_batch(self.tid, self.cid, it["id"], "B1", "Approved after retest")
        self.assertEqual(rel["status"], "active")
        self.assertIsNone(rel["quarantine_reason"])

        # R16: Quality dispatch clearance blocks delivery until cleared
        class StubQMS:
            cleared = False
            def dispatch_clearance(self, tid: str, cid: str, order_id: str) -> dict:
                if self.cleared:
                    return {"cleared": True, "waiting_for": []}
                return {"cleared": False, "waiting_for": [{"insp_no": "INSP-1", "item_id": it["id"], "status": "pending"}]}

        prev_qms = self.app.services.get("qms")
        stub = StubQMS()
        self.app.services["qms"] = stub
        try:
            with self.assertRaises(ValueError):
                self.sales.deliver_and_invoice(self.tid, self.cid, so["id"], self.main)
            stub.cleared = True
            dlv = self.sales.deliver_and_invoice(self.tid, self.cid, so["id"], self.main)
            # C14: HSN code included on delivery invoice line
            self.assertEqual(dlv["invoice"]["lines"][0]["hsn_sac"], "8413")
        finally:
            if prev_qms is None:
                self.app.services.pop("qms", None)
            else:
                self.app.services["qms"] = prev_qms

    def test_R18_unique_indexes_handle_legacy_duplicates(self) -> None:
        # Simulate duplicate audit seq and duplicate journal_no before unique indexes exist
        self.app.db.execute("DROP INDEX IF EXISTS uq_core_audit_tenant_seq")
        self.app.db.execute("DROP INDEX IF EXISTS uq_fin_journals_no")

        self.app.db.execute(
            "INSERT INTO core_audit_logs (id, tenant_id, seq, actor_id, action, entity_type, entity_id, old_values_json, new_values_json, ip_address, prev_hash, entry_hash, created_at) "
            "VALUES ('aud_d1', ?, 99, 'u1', 'test.a', 'x', '1', '', '', '', '0', 'h1', '2026-01-01T00:00:00+00:00')",
            (self.tid,),
        )
        self.app.db.execute(
            "INSERT INTO core_audit_logs (id, tenant_id, seq, actor_id, action, entity_type, entity_id, old_values_json, new_values_json, ip_address, prev_hash, entry_hash, created_at) "
            "VALUES ('aud_d2', ?, 99, 'u1', 'test.b', 'x', '2', '', '', '', '0', 'h2', '2026-01-01T00:00:01+00:00')",
            (self.tid,),
        )
        _migrate_core_002_hardening(self.app.db)
        rows = self.app.db.fetchall("SELECT id, seq, entry_hash FROM core_audit_logs WHERE id IN ('aud_d1', 'aud_d2') ORDER BY id")
        # Original audit seq numbers and hashes are preserved intact
        self.assertEqual([(r["seq"], r["entry_hash"]) for r in rows], [(99, "h1"), (99, "h2")])
        warnings = self.app.migrator.list_warnings("core_002_hardening")
        self.assertEqual(len(warnings), 2)

        self.app.db.execute(
            "INSERT INTO fin_journals (id, tenant_id, company_id, journal_no, entry_date, description, total_debit, total_credit, status, created_at) "
            "VALUES ('jrn_d1', ?, ?, 'JV-DUP-1', '2026-01-01', 'd1', '10.00', '10.00', 'posted', '2026-01-01T00:00:00+00:00')",
            (self.tid, self.cid),
        )
        self.app.db.execute(
            "INSERT INTO fin_journals (id, tenant_id, company_id, journal_no, entry_date, description, total_debit, total_credit, status, created_at) "
            "VALUES ('jrn_d2', ?, ?, 'JV-DUP-1', '2026-01-01', 'd2', '10.00', '10.00', 'posted', '2026-01-01T00:00:01+00:00')",
            (self.tid, self.cid),
        )
        _migrate_fin_003_unique_journal_no(self.app.db)
        j2 = self.app.db.fetchone("SELECT journal_no, original_journal_no FROM fin_journals WHERE id = 'jrn_d2'")
        self.assertEqual(j2["original_journal_no"], "JV-DUP-1")
        self.assertNotEqual(j2["journal_no"], "JV-DUP-1")
        self.assertEqual(len(self.app.migrator.list_warnings("fin_003_unique_journal_no")), 2)

    def test_C4_partial_C5_C6_C12_C13_procurement_and_ledger_reconciliation(self) -> None:
        it = self.inv.create_item(self.tid, self.cid, "STL-1", "Steel", valuation_method="FIFO", tax_rate=18)
        v = self.proc.create_vendor(self.tid, self.cid, "V-C5", "Steel Supplier")

        # C13: Two PO lines for the same item
        po = self.proc.create_po(
            self.tid, self.cid, v["id"],
            [
                {"item_id": it["id"], "qty": 10, "unit_cost": 100, "tax_rate": 18},
                {"item_id": it["id"], "qty": 10, "unit_cost": 100, "tax_rate": 18},
            ],
        )
        grn1 = self.proc.receive_grn(self.tid, self.cid, po["id"], self.main, [{"item_id": it["id"], "qty_received": 10}])
        # C4 partial billing should not mark PO fully billed
        self.proc.create_3way_matched_bill(self.tid, self.cid, grn1["id"], "INV-PART-1")
        self.assertEqual(self.proc.get_po(self.tid, po["id"])["status"], "partial_received")

        grn2 = self.proc.receive_grn(self.tid, self.cid, po["id"], self.main, [{"item_id": it["id"], "qty_received": 10}])
        po_after = self.proc.get_po(self.tid, po["id"])
        self.assertEqual([float(l["received_qty"]) for l in po_after["lines"]], [10.0, 10.0])

        # C6 & C5: Landed cost reaches stock valuation AND creates AP bill matching GL 2000
        self.proc.apply_landed_cost(self.tid, self.cid, grn2["id"], freight_cost=600)
        bal = self.inv.get_stock_balance(self.tid, self.cid, it["id"], self.main)
        self.assertEqual(bal["stock_value"], 2600.0)
        self.assertEqual(self.fin.get_account_balance(self.tid, self.cid, "1200")["balance"], 2600.0)

        self.proc.create_3way_matched_bill(self.tid, self.cid, grn2["id"], "INV-PART-2")
        self.assertEqual(self.proc.get_po(self.tid, po["id"])["status"], "billed")

        # C5: Purchase return reverses input GST and creates AP debit note
        self.proc.create_purchase_return(self.tid, self.cid, v["id"], it["id"], self.main, 2, 100, "Defective", grn_id=grn1["id"])
        ap_aging_total = round(sum(self.fin.get_aging_report(self.tid, self.cid, "ap")["buckets"].values()), 2)
        ap_gl = round(self.fin.get_account_balance(self.tid, self.cid, "2000")["balance"], 2)
        self.assertEqual(ap_aging_total, ap_gl)
        gst = self.fin.get_gst_summary(self.tid, self.cid)
        itc_gl = round(self.fin.get_account_balance(self.tid, self.cid, "1300")["balance"], 2)
        self.assertEqual(round(gst["gstr2b_itc"]["eligible_itc"], 2), itc_gl)

        # C12: qc_hold routes stock to quarantine warehouse (not immediately available)
        it_qc = self.inv.create_item(self.tid, self.cid, "QC-1", "QC Item", track_batch=True)
        po_qc = self.proc.create_po(self.tid, self.cid, v["id"], [{"item_id": it_qc["id"], "qty": 5, "unit_cost": 50}])
        self.proc.receive_grn(self.tid, self.cid, po_qc["id"], self.main, [{"item_id": it_qc["id"], "qty_received": 5, "batch_no": "BQ1"}], qc_hold=True)
        self.assertEqual(self.inv.get_stock_balance(self.tid, self.cid, it_qc["id"])["available"], 0.0)
        # C16: list_items includes quarantine stock value matching GL 1200
        items = self.inv.list_items(self.tid, self.cid)
        total_item_val = round(sum(i["stock_value"] for i in items), 2)
        gl_1200 = round(self.fin.get_account_balance(self.tid, self.cid, "1200")["balance"], 2)
        self.assertEqual(total_item_val, gl_1200)

    def test_C5_aging_overpayment_C8_C9_C11_C15_C17_C18_and_routes(self) -> None:
        it = self.inv.create_item(self.tid, self.cid, "S-1", "Widget", tax_rate=10)
        self.inv.record_manual_movement(self.tid, self.cid, it["id"], self.main, 20, unit_cost=100, movement_type="opening")
        # C15: Manual movement updates GL 1200
        self.assertEqual(self.fin.get_account_balance(self.tid, self.cid, "1200")["balance"], 2000.0)

        # C11: Unbilled open orders count against credit limit
        cust = self.sales.create_customer(self.tid, self.cid, "CUST-LIM", "Limited Buyer", credit_limit=1000)
        so1 = self.sales.create_sales_order(self.tid, self.cid, cust["id"], [{"item_id": it["id"], "qty": 3, "unit_price": 200, "tax_rate": 10}], warehouse_id=self.main)
        with self.assertRaises(ValueError):
            self.sales.create_sales_order(self.tid, self.cid, cust["id"], [{"item_id": it["id"], "qty": 3, "unit_price": 200, "tax_rate": 10}], warehouse_id=self.main)

        dlv = self.sales.deliver_and_invoice(self.tid, self.cid, so1["id"], self.main)
        inv_id = dlv["invoice"]["id"]
        # C5: Overpayment rejected
        with self.assertRaises(ValueError):
            self.fin.record_payment(self.tid, self.cid, "inbound", "customer", cust["id"], 9999, invoice_id=inv_id)

        # C5: AR aging subtracts credit notes and matches GL 1100
        self.sales.process_rma(self.tid, self.cid, cust["id"], it["id"], self.main, 1, 200, "Damaged", order_id=so1["id"])
        ar_aging_total = round(sum(self.fin.get_aging_report(self.tid, self.cid, "ar")["buckets"].values()), 2)
        ar_gl = round(self.fin.get_account_balance(self.tid, self.cid, "1100")["balance"], 2)
        self.assertEqual(ar_aging_total, ar_gl)

        # C8: One bad POS sale does not block subsequent sales in the batch
        res = self.sales.sync_pos_batch(
            self.tid, self.cid, self.main,
            [
                {"client_txn_id": "BAD-1", "items": [{"item_id": it["id"], "qty": -2, "unit_price": 200, "tax_rate": 10}]},
                {"client_txn_id": "GOOD-1", "items": [{"item_id": it["id"], "qty": 2, "unit_price": 200, "tax_rate": 10}], "payments": [{"mode": "cash", "amount": 440}]},
            ],
        )
        self.assertEqual(res["synced_count"], 1)
        self.assertEqual(len(res["failed"]), 1)
        self.assertEqual(res["failed"][0]["client_txn_id"], "BAD-1")

        # C9: Cash forecast excludes opening/capital entries and requires >= 3 months
        self.fin.post_journal_entry(
            self.tid, self.cid,
            [{"account_code": "1010", "debit": 2500000, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": 2500000}],
            "Initial Share Capital & Opening Bank Balance", entry_date="2026-08-01",
        )
        self.fin.post_journal_entry(
            self.tid, self.cid,
            [{"account_code": "1010", "debit": 1000, "credit": 0}, {"account_code": "4000", "debit": 0, "credit": 1000}],
            "Oct inflow", entry_date="2026-10-15",
        )
        fc_short = self.bi.forecast_cash_flow(self.tid, self.cid, periods=2)
        self.assertEqual(fc_short["status"], "not_enough_history")
        self.assertIn("not enough history", fc_short["message"].lower())
        self.assertNotIn("2026-08", fc_short["months"])

        self.fin.post_journal_entry(
            self.tid, self.cid,
            [{"account_code": "1010", "debit": 1500, "credit": 0}, {"account_code": "4000", "debit": 0, "credit": 1500}],
            "Nov inflow", entry_date="2026-11-15",
        )
        fc = self.bi.forecast_cash_flow(self.tid, self.cid, periods=2)
        self.assertEqual(fc["basis"], "ledger_monthly_cash_flow")
        self.assertEqual(fc["status"], "ok")
        self.assertIn("2026-10", fc["months"])
        self.assertIn("2026-11", fc["months"])
        self.assertNotIn("2026-08", fc["months"])

        # C17: Current ratio excludes fixed assets
        self.fin.create_fixed_asset(self.tid, self.cid, "FA-1", "Press", "Machinery", "2026-10-01", 500000, post_capitalization=True)
        stmts = self.fin.financial_statements(self.tid, self.cid)
        bs = stmts["balance_sheet"]
        self.assertLess(bs["current_assets"], bs["total_assets"])
        expected_cr = round(bs["current_assets"] / bs["current_liabilities"], 2) if bs["current_liabilities"] > 0 else 0.0
        self.assertEqual(stmts["ratios"]["current_ratio"], expected_cr)

        # C18: Duplicate customer code via HTTP API returns 400 with clear wording (no raw SQL constraint text)
        admin = self.app.auth.create_user(self.tid, "adm@x.test", "Admin", "Secret@1234", roles=["Admin"])
        tok = self.app.auth.issue_jwt(admin)
        status, _, payload = self.app.handle_api(
            "POST", "/api/v1/sales/customers", {},
            {"Authorization": "Bearer " + tok},
            {"code": "CUST-LIM", "name": "Duplicate Customer"},
        )
        self.assertEqual(status, 400)
        err_text = payload.decode("utf-8")
        self.assertRegex(err_text, r"(?i)code '?CUST-LIM'? is already used")
        self.assertNotIn("UNIQUE constraint", err_text)

        # Someone who can't approve orders can't lift the credit limit in the request
        seller = self.app.auth.create_user(self.tid, "sel@x.test", "Seller", "Secret@1234", roles=["SalesManager"])
        tok = self.app.auth.issue_jwt(seller)
        so_status, _, _ = self.app.handle_api(
            "POST", "/api/v1/sales/orders", {},
            {"Authorization": "Bearer " + tok},
            {"customer_id": cust["id"], "enforce_credit_limit": False, "warehouse_id": self.main, "lines": [{"item_id": it["id"], "qty": 10, "unit_price": 200, "tax_rate": 10}]},
        )
        self.assertEqual(so_status, 400)

    def test_demo_seed_subledgers_match_general_ledger(self) -> None:
        self.app.seed_demo_data()
        cockpit = self.bi.get_cockpit(self.tid, self.cid, "ceo")
        kpis = cockpit["kpis"]
        self.assertTrue(kpis["books_balanced"])
        self.assertEqual(round(kpis["inventory_value"], 2), round(self.fin.get_account_balance(self.tid, self.cid, "1200")["balance"], 2))
        self.assertEqual(round(kpis["ar_outstanding"], 2), round(self.fin.get_account_balance(self.tid, self.cid, "1100")["balance"], 2))
        self.assertEqual(round(kpis["ap_outstanding"], 2), round(self.fin.get_account_balance(self.tid, self.cid, "2000")["balance"], 2))

        # Verify upgrade flag check sets must_change_password on default demo account
        self.app.db.execute("UPDATE core_users SET must_change_password = 0 WHERE tenant_id = ? AND email = 'admin@msme-erp.local'", (self.tid,))
        _migrate_core_003_demo_pw_flag(self.app.db)
        row = self.app.db.fetchone("SELECT must_change_password FROM core_users WHERE tenant_id = ? AND email = 'admin@msme-erp.local'", (self.tid,))
        self.assertEqual(int(row["must_change_password"]), 1)


if __name__ == "__main__":
    unittest.main()
