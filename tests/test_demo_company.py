from __future__ import annotations

import os
import tempfile
import unittest

from tools.demo_company import build


class TestDemoCompany(unittest.TestCase):
    def test_books_agree_and_existing_data_is_safe(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "demo.db")
            made = build(path, days=70)
            self.assertTrue(made["balanced"])
            self.assertAlmostEqual(made["stock_account"], made["stock_value"], delta=0.05)
            self.assertGreater(made["statements"]["profit_and_loss"]["revenue"], 100000)
            with self.assertRaises(SystemExit):
                build(path)


if __name__ == "__main__":
    unittest.main()
