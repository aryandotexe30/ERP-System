"""Reading many things at once gives the same answers as reading them one by one."""
from __future__ import annotations

import os
import tempfile
import unittest
from decimal import Decimal

from apps.api.app import ERPApplication
from packages.core.config import AppConfig


class BulkReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = ERPApplication(AppConfig.from_env(db_path=os.path.join(cls.tmp.name, "x.db"), storage_dir=cls.tmp.name))
        seeded = cls.app.seed_demo_data()
        cls.k = (seeded["tenant_id"], seeded["company_id"])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.app.db.close()
        cls.tmp.cleanup()

    def count(self, run) -> int:
        asked, real = [], self.app.db.fetchall
        self.app.db.fetchall = lambda *a: asked.append(a) or real(*a)
        try:
            run()
        finally:
            del self.app.db.fetchall
        return len(asked)

    def test_account_balances(self) -> None:
        fin = self.app.services["finance"]
        fin.post_journal_entry(*self.k, [{"account_code": "1000", "debit": 0.1, "credit": 0}, {"account_code": "1000", "debit": 0.2, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": 0.3}], description="Paise")
        balances = fin.get_account_balances(*self.k)
        for code, found in balances.items():
            rows = self.app.db.fetchall("SELECT debit, credit FROM fin_journal_lines WHERE tenant_id = ? AND company_id = ? AND account_code = ?", (*self.k, code))
            self.assertEqual((found["debit"], found["credit"]), tuple(float(sum((Decimal(r[side]) for r in rows), Decimal(0))) for side in ("debit", "credit")), code)
            self.assertEqual(fin.get_account_balance(*self.k, code), found)
        self.assertRaises(KeyError, fin.get_account_balance, *self.k, "nope")
        self.assertTrue(fin.trial_balance(*self.k)["balanced"])
        self.assertLess(self.count(lambda: fin.financial_statements(*self.k)), 12)

    def test_stock(self) -> None:
        inv = self.app.services["inventory"]
        houses = inv.ensure_default_warehouses(*self.k)
        main, hold = houses["MAIN"]["id"], houses["QUAR"]["id"]
        pump = inv.get_item(self.k[0], "PUMP-100")["id"]
        inv.record_stock_movement(*self.k, pump, hold, 3, 4500, batch_no="B-HOLD")
        inv.reserve_stock(*self.k, pump, main, 2, "test", "1")
        inv.quarantine_batch(*self.k, pump, "B-2026-01", "check")
        for place in (None, main, hold):
            many = inv.get_stock_balances(*self.k, place)
            for item in inv.list_items(*self.k, place):
                one, all_of_it = inv.get_stock_balance(*self.k, item["id"], place), inv.get_stock_balance(*self.k, item["id"], place, include_quarantine=True)
                self.assertEqual(many[item["id"]], one)
                self.assertEqual((item["on_hand"], item["stock_value"], item["available"], item["reserved"]), (all_of_it["on_hand"], all_of_it["stock_value"], one["available"], one["reserved"]))
        self.assertGreater(inv.get_stock_balance(*self.k, pump)["quarantined"], 0)

    def test_users_orders_and_customers(self) -> None:
        tid, auth, s = self.k[0], self.app.auth, self.app.services
        self.assertEqual(auth.list_users(tid), [auth.get_user(tid, u["id"]) for u in auth.list_users(tid)])
        self.assertEqual(auth.get_user(tid, auth.list_users(tid)[1]["id"])["permissions"], auth.get_user_permissions(tid, auth.list_users(tid)[1]["id"]))
        for po in s["procurement"].list_pos(*self.k):
            self.assertEqual([ln["id"] for ln in po["lines"]], [ln["id"] for ln in s["procurement"].get_po(tid, po["id"])["lines"]])
        for journal in s["finance"].list_journals(*self.k):
            self.assertEqual(journal["lines"], s["finance"].get_journal(tid, journal["id"])["lines"])
        for c in s["sales"].list_customers(*self.k):
            one = s["finance"].get_customer_credit_status(*self.k, c["id"], float(c["credit_limit"]))
            self.assertEqual((c["outstanding"], c["credit_hold"]), (one["outstanding"], one["credit_hold"]))


if __name__ == "__main__":
    unittest.main()
