from __future__ import annotations

import base64
import datetime as dt
import os
import tempfile
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from tools.demo_company import build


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
            app.db.close()
            with self.assertRaises(SystemExit):
                build(path)


if __name__ == "__main__":
    unittest.main()
