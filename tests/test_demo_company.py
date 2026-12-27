from __future__ import annotations

import base64
import datetime as dt
import os
import sqlite3
import tempfile
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from tools.demo_company import Clock, build


class TestDemoCompany(unittest.TestCase):
    def test_books_agree_and_existing_data_is_safe(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "demo.db")
            today = dt.date.today().isoformat()
            made = build(path, days=70)
            self.assertTrue(made["balanced"])
            self.assertAlmostEqual(made["stock_account"], made["stock_value"], delta=0.05)
            self.assertGreater(made["statements"]["profit_and_loss"]["revenue"], 100000)
            app = ERPApplication(AppConfig.from_env(db_path=path))
            bank, key = app.services["bank_matching"], (app.tenancy.ensure_default_tenant()["id"],)
            key += (app.tenancy.ensure_default_company(key[0])["id"],)
            with open(made["bank"]["path"], "rb") as f:
                account = bank.accounts(*key)[0]["id"]
                read = bank.import_statement(*key, account, "s.csv", base64.b64encode(f.read()).decode(), "t")
            self.assertEqual((read["added"], read["gaps"]), (made["bank"]["lines"], 0))
            self.assertGreater(read["matched"], read["added"] / 2)
            found = bank.reconciliation(*key, account, today)
            self.assertEqual((found["opening_gap"], found["agrees"]), (0, True))
            self.assertIn(-118, [ln["amount"] for ln in found["not_in_books"]])
            with open(made["gstr2b"]["path"], "rb") as f:
                got = app.services["gstr2b"].add_file(*key, made["gstr2b"]["period"], "2b.json", base64.b64encode(f.read()).decode(), "t")
            found_as = [r["how"] for r in got["rows"]]
            self.assertEqual((found_as.count("missing"), found_as.count("amount"), [b["their_no"] for b in got["waiting"] if not b["late"] and b["kind"] == "invoice"]), (1, 1, [made["gstr2b"]["left_out"]]))
            app.db.close()
            db = sqlite3.connect(path)
            rows = [(no.rpartition("-"), day) for no, day in db.execute("SELECT invoice_no, issue_date FROM fin_ar_invoices ORDER BY invoice_no")]
            db.close()
            for (one, day), (two, later) in zip(rows, rows[1:]):
                if one[0] == two[0]:
                    self.assertEqual(int(two[2]), int(one[2]) + 1)
                    self.assertLessEqual(day, later)
            with self.assertRaises(SystemExit):
                build(path)

    def test_numbers_restart_each_financial_year(self) -> None:
        clock = Clock()
        with clock:
            clock.go(clock.real_date(2027, 3, 31))
            app = ERPApplication(AppConfig(db_path=":memory:"))
            tid = app.tenancy.ensure_default_tenant()["id"]
            cid = app.tenancy.ensure_default_company(tid)["id"]
            number = lambda key, **more: app.custom_fields.next_number(tid, cid, key, **more)  # noqa: E731
            self.assertEqual([number("INV"), number("INV"), number("X", prefix="X-")], ["INV-26-27-0001", "INV-26-27-0002", "X-0001"])
            app.db.execute("UPDATE core_number_series SET prefix = 'INV-2026-', next_value = 88 WHERE series_key = 'INV'")
            self.assertEqual(number("INV"), "INV-2026-0088")  # a series begun before this rule runs on until April
            clock.go(clock.real_date(2027, 4, 1))
            self.assertEqual([number("INV"), number("INV"), number("X", prefix="X-")], ["INV-27-28-0001", "INV-27-28-0002", "X-0002"])
            app.db.close()


if __name__ == "__main__":
    unittest.main()
