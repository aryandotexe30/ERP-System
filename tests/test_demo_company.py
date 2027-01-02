from __future__ import annotations

import base64
import datetime as dt
import os
import sqlite3
import tempfile
import unittest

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
            # The reasons for the profit add up to the ledger, with every module's records in it
            start = (dt.date.today() - dt.timedelta(days=30)).isoformat()
            review, booked = app.services["insights"].review(*key, start, today), app.services["reports"].profit(*key, start, today)
            parts = {p["key"]: p["earned"] for p in review["parts"]}
            self.assertEqual(review["net"], booked["net"])
            self.assertAlmostEqual(sum(parts.values()) - sum(c["amount"] for c in review["costs"]), booked["net"], places=2)
            self.assertAlmostEqual(sum(b["amount"] for b in review["bridge"]), review["net"] - review["compared"]["net"], places=2)
            self.assertTrue(review["areas"]["cash"]["agrees"])
            self.assertAlmostEqual(sum(r["extra"] for r in review["areas"]["production"]["rows"]), -parts["production"], delta=1)
            self.assertTrue(review["areas"]["projects"]["rows"] and review["areas"]["transport"]["rows"])
            with open(made["gstr2b"]["path"], "rb") as f:
                got = app.services["gstr2b"].add_file(*key, made["gstr2b"]["period"], "2b.json", base64.b64encode(f.read()).decode(), "t")
            found_as = [r["how"] for r in got["rows"]]
            self.assertEqual((found_as.count("missing"), found_as.count("amount"), [b["their_no"] for b in got["waiting"] if not b["late"] and b["kind"] == "invoice"]), (1, 1, [made["gstr2b"]["left_out"]]))
            app.db.close()
            db = sqlite3.connect(path)
            now = dt.datetime.now(dt.timezone.utc).isoformat()
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                for column in [c[1] for c in db.execute(f"PRAGMA table_info({table})") if c[1] in ("created_at", "updated_at", "ended_at", "decided_at", "read_at", "sent_at")]:
                    self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} > ? AND {column} LIKE '____-__-__T%'", (now,)).fetchone()[0], 0, f"{table}.{column} is in the future")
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
