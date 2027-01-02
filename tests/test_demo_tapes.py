"""The tape maker holds the cases a planner gets wrong. The right answers were worked out by hand and are in tools/demo_tapes.py."""
from __future__ import annotations

import datetime as dt
import os
import tempfile
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from tools.demo_tapes import ANSWERS, build

TODAY = dt.date(2026, 12, 28)


class DemoTapes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.folder.name, "tapes.db")
        cls.built = build(cls.path, TODAY)
        cls.app = ERPApplication(AppConfig.from_env(db_path=cls.path))
        company = cls.app.tenancy.ensure_default_company("default")["id"]
        # The planner reads the clock, so it must be the day the company was built for.
        from tools.demo_company import Clock
        clock = Clock()
        with clock:
            clock.go(TODAY)
            planner = cls.app.services["planning"]
            cls.plan, cls.look, cls.record = planner.plan("default", company), planner.outlook("default", company), planner.record("default", company)
            cls.work = planner.production("default", company)
        cls.items = {r["sku"]: r for r in cls.plan["products"] + cls.plan["materials"]}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.app.db.close()
        cls.folder.cleanup()

    def customer(self, sku, name):
        return next(c for c in self.items[sku]["customers"] if c["name"] == name)

    def test_books_and_store_agree(self) -> None:
        self.assertTrue(self.built["balanced"])
        self.assertAlmostEqual(float(self.built["stock_account"]), float(self.built["stock_value"]), places=2)
        self.assertGreater(self.built["statements"]["profit_and_loss"]["net_profit"], 0)

    def test_what_to_stock_and_what_to_make_to_order(self) -> None:
        got = {True: [], False: []}
        for r in self.plan["products"]:
            got[r["policy"] == "stock"].append(r["sku"])
        self.assertEqual((sorted(got[True]), sorted(got[False])), (sorted(ANSWERS["stock"]), sorted(ANSWERS["order"])))

    def test_the_whole_lead_time_starts_with_the_imported_film(self) -> None:
        self.assertEqual(self.items["FG-HTP25"]["lead_full"]["days"], ANSWERS["film_days"])

    def test_a_very_large_order_stays_out_of_the_forecast(self) -> None:
        tape, answer = self.items["FG-DST24"], ANSWERS["large_order"]
        order = next(o for o in tape["large"] if o["left"])
        self.assertEqual((order["qty"], order["others"], order["months"], order["firm"]), (answer["qty"], answer["others"], answer["months"], False))
        self.assertEqual(tape["sales_next"][1], answer["others"])

    def test_the_three_screens_agree_on_what_runs_short(self) -> None:
        pigment = self.items["RM-PIG"]
        self.assertEqual((pigment["state"], pigment["free"] < 0), ("short", True))  # the order for 50,000 brown rolls needs more than there is
        rows = {r["id"]: r for r in self.items.values()}
        self.assertIn(pigment["id"], [m["id"] for m in self.work["buy"]])
        self.assertEqual({rows[m["id"]]["state"] for m in self.work["buy"]}, {"short"})
        likely = [r["key"].split(":", 1)[1] for r in self.look["risks"] if r["kind"] == "material" and r["chance"] >= 0.5]
        self.assertIn(pigment["id"], likely)
        self.assertEqual({rows[i]["state"] for i in likely}, {"short"})

    def test_customers_that_stopped_grew_or_buy_in_a_season(self) -> None:
        stopped = self.customer("FG-CLR48", ANSWERS["stopped"])
        self.assertEqual((stopped["kind"], stopped["counted"]), ("stopped", False))
        growing = self.customer("FG-CLR48", ANSWERS["growing"])
        self.assertEqual(growing["direction"]["way"], "growing")
        self.assertAlmostEqual(growing["direction"]["per_month"], 260, delta=60)  # planted: 260 rolls more every month
        paint = self.customer("FG-MSK24", ANSWERS["seasonal"])
        self.assertEqual(paint["kind"], "seasonal")
        by_month = dict(zip(self.plan["coming"], paint["next"]))
        self.assertEqual({m[-2:] for m, q in by_month.items() if q > 0}, {"08", "09", "10", "11"})

    def test_a_customer_who_says_too_much_is_corrected(self) -> None:
        name, share = ANSWERS["says_too_much"]
        found = self.customer("FG-BRN48", name)
        self.assertAlmostEqual(found["said_rate"]["share"], share, places=6)
        self.assertAlmostEqual(found["next"][1], 7500 * share, places=2)

    def test_agreed_weekly_deliveries_and_real_delivery_times(self) -> None:
        self.assertEqual(self.items["PK-CORE"]["supply"]["deliveries"]["every"], 7)
        self.assertGreaterEqual(self.items["RM-BOPP"]["supply"]["receipts"], 5)
        self.assertAlmostEqual(self.items["RM-BOPP"]["supply"]["days"], 18, delta=2.5)

    def test_the_risks_that_were_planted_are_found(self) -> None:
        risks = {r["key"]: r for r in self.look["risks"]}
        late = next(b for b in self.look["buyers"] if b["name"] == "Omkalpa Online Retail")
        self.assertAlmostEqual(late["terms"] + late["late"], 90, delta=6)  # agrees 30 days and pays in 90
        self.assertEqual(late["very_late"], 1.0)
        self.assertTrue(any(k.startswith("machine:") and r["chance"] > 0.9 for k, r in risks.items()))  # 50,000 rolls in ten days
        self.assertTrue(any(k.startswith("cancel:") for k in risks))
        self.assertTrue(0.05 < self.look["below"] < 0.95)
        leaving = max(self.look["switches"], key=lambda s: s["chance"])
        self.assertEqual((leaving["id"], leaving["now"]), (self.items[ANSWERS["leaving_stock"]]["id"], "stock"))

    def test_old_predictions_hold_up(self) -> None:
        self.assertLess(self.record["demand"]["miss"], self.record["demand"]["plain"])
        self.assertGreater(self.record["switches"]["right"], self.record["switches"]["plain"])  # two products really changed over
        for part in ("collections", "deliveries"):
            self.assertGreaterEqual(self.record[part]["inside"] / self.record[part]["tests"], 0.65)

    def test_small_orders_are_grouped_and_kept_and_the_huge_one_is_split(self) -> None:
        best, dates, _ = self.work["plans"]
        self.assertLess(best["changeovers"], dates["changeovers"])
        self.assertLessEqual(best["late_value"] * best["late_days"], dates["late_value"] * dates["late_days"])
        late = [o for o in self.work["orders"] if o["rest"]]
        self.assertEqual((late[0]["product"], late[0]["qty"]), ("Brown Packing Tape 48mm x 65m", 50000))
        # The order that set itself up got the first day with room behind the huge one. This plan may run it a few days after that day, and far before the customer asked for it.
        for order in late[1:]:
            self.assertEqual((order["product"], order["qty"]), ("Clear Tape 24mm x 65m", 1440))
            self.assertLess((dt.date.fromisoformat(order["ready"]) - dt.date.fromisoformat(order["due"])).days, 7)
        self.assertEqual(len(self.work["orders"]), 11)
        # By hand: ten working days of 408 minutes are 4,080. Less about 550 for what goes first, 0.15 minutes a roll gives 23,500, and some are in the store.
        self.assertAlmostEqual(late[0]["in_time"] - late[0]["stock"], 23500, delta=1500)

    def test_it_never_writes_over_a_database(self) -> None:
        with self.assertRaises(SystemExit):
            build(self.path, TODAY)


if __name__ == "__main__":
    unittest.main()
