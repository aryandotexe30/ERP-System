from __future__ import annotations

import datetime as dt
import unittest

from packages.modules.planning.history import month_after
from tests.test_manufacturing import ManufacturingCase


class PlanningCase(ManufacturingCase):
    """FG and SLOW are made from SUB, and SUB from RAW. History is written by moving the date of each order back."""

    def setUp(self) -> None:
        super().setUp()
        self.plan = self.app.services["planning"]
        self.sales, self.proc = self.app.services["sales"], self.app.services["procurement"]
        self.slow = self.item("SLOW")
        self.bom(self.sub, [{"item_id": self.raw, "qty": 2}])
        for made in (self.fg, self.slow):
            self.bom(made, [{"item_id": self.sub, "qty": 3}])
        self.svc.set_item_params(*self.ctx, {"item_id": self.fg, "lead_time_days": 4}, self.maker)
        self.svc.set_item_params(*self.ctx, {"item_id": self.slow, "lead_time_days": 6}, self.maker)
        self.svc.set_item_params(*self.ctx, {"item_id": self.sub, "lead_time_days": 2}, self.maker)
        self.svc.set_item_params(*self.ctx, {"item_id": self.raw, "lead_time_days": 30}, self.maker)
        self.regular, self.irregular = (self.sales.create_customer(*self.ctx, c, c)["id"] for c in ("Regular", "Irregular"))
        self.month = f"{dt.date.today():%Y-%m}"

    def ordered(self, customer, item_id, qty, back, deliver=True):
        order = self.sales.create_sales_order(*self.ctx, customer, [{"item_id": item_id, "qty": qty, "unit_price": 1}], reserve_stock=False)
        self.app.db.execute("UPDATE sales_orders SET order_date = ? WHERE id = ?", (month_after(self.month, -back) + "-03", order["id"]))
        if deliver:
            self.app.db.execute("UPDATE sales_orders SET status = 'invoiced' WHERE id = ?", (order["id"],))
            self.app.db.execute("UPDATE sales_order_lines SET delivered_qty = qty WHERE order_id = ?", (order["id"],))
        return order

    def year(self, item_id=None, qty=100, months=12):
        for back in range(months, 0, -1):
            self.ordered(self.regular, item_id or self.fg, qty, back)

    def found(self):
        plan = self.plan.plan(*self.ctx)
        return {r["sku"]: r for r in [*plan["products"], *plan["materials"]]}


class TestPlan(PlanningCase):
    def test_regular_product_is_stocked_with_its_materials_and_a_rare_one_is_not(self) -> None:
        self.year()
        self.ordered(self.irregular, self.slow, 5, 9)
        self.ordered(self.irregular, self.slow, 5, 2)
        f = self.found()
        self.assertEqual({k: r["stocked"] for k, r in f.items()}, {"FG": True, "SLOW": False, "SUB": True, "RAW": True})
        self.assertEqual((f["FG"]["per_month"], f["SUB"]["per_month"], f["RAW"]["per_month"]), (100, 300, 600))
        self.assertEqual((f["FG"]["lead"]["days"], f["FG"]["lead_full"]["days"], f["SLOW"]["lead_full"]["days"]), (4, 36, 38))
        self.assertEqual([c["name"] for c in f["SLOW"]["lead_full"]["chain"]], ["RAW", "SUB", "SLOW"])
        self.assertAlmostEqual(f["FG"]["minimum"], 10)       # no ups and downs, so only the 10% for new customers
        self.assertAlmostEqual(f["FG"]["order_at"], 10 + 100 * 4 / (365.25 / 12))
        self.assertEqual((f["RAW"]["state"], f["FG"]["state"]), ("enough", "out"))

    def test_one_large_order_does_not_raise_the_stock_but_is_shown(self) -> None:
        self.year()
        before = self.found()["FG"]
        order = self.ordered(self.irregular, self.fg, 2000, 3, deliver=False)
        after = self.found()["FG"]
        self.assertEqual((before["per_month"], before["minimum"]), (after["per_month"], after["minimum"]))
        self.assertEqual([(x["number"], x["qty"], x["others"], x["months"], x["firm"]) for x in after["large"]], [(order["order_no"], 2000, 100, 20, False)])
        self.assertEqual(after["waiting"], 2000)
        self.plan.set_rule(*self.ctx, {"item_id": self.fg, "customer_id": self.irregular, "policy": "stock"}, self.maker)
        self.assertGreater(self.found()["FG"]["per_month"], 500)

    def test_open_orders_count_for_the_materials_behind_them(self) -> None:
        self.year(qty=10)
        f = self.found()
        self.assertEqual((f["RAW"]["state"], f["RAW"]["for_orders"], f["RAW"]["free"]), ("enough", 0, 1000))
        self.inv.record_stock_movement(*self.ctx, self.fg, self.main, 40, unit_cost=1, movement_type="opening")
        self.inv.record_stock_movement(*self.ctx, self.sub, self.main, 30, unit_cost=1, movement_type="opening")
        self.ordered(self.irregular, self.fg, 340, 0, deliver=False)
        f = self.found()
        # 340 less 40 in the store is 300 to make: 900 of SUB, less 30, is 870 to make: 1,740 of RAW, and 1,000 is there.
        self.assertEqual((f["FG"]["free"], f["SUB"]["for_orders"], f["SUB"]["free"], f["RAW"]["for_orders"], f["RAW"]["free"]), (-300, 900, -870, 1740, -740))
        self.assertEqual((f["RAW"]["state"], f["RAW"]["per_month"]), ("short", 60))  # get more now, but the forecast is as before
        self.assertAlmostEqual(f["RAW"]["more"], f["RAW"]["order_at"] + 60 + 740, delta=1)

    def test_material_only_bought_to_order_is_asked_for_when_an_order_needs_it(self) -> None:
        self.ordered(self.irregular, self.slow, 100, 0, deliver=False)
        self.assertEqual((self.found()["RAW"]["state"], self.found()["RAW"]["more"]), ("order", 0))  # 600 needed, 1,000 there
        self.ordered(self.irregular, self.slow, 100, 0, deliver=False)
        f = self.found()
        self.assertEqual((f["SLOW"]["state"], f["RAW"]["stocked"], f["RAW"]["state"], f["RAW"]["more"]), ("order", False, "short", 200))

    def test_a_customer_who_stopped_is_not_planned_for(self) -> None:
        self.year()
        for back in range(12, 3, -1):
            self.ordered(self.irregular, self.fg, 50, back)
        f = self.found()["FG"]
        self.assertEqual({c["name"]: (c["kind"], c["counted"]) for c in f["customers"]}, {"Regular": ("regular", True), "Irregular": ("stopped", False)})
        self.assertEqual(f["per_month"], 100)

    def test_what_a_customer_says_is_corrected_by_what_they_buy(self) -> None:
        self.year(qty=80)
        for back in (3, 2, 1):
            self.plan.save_customer_forecast(*self.ctx, {"item_id": self.fg, "customer_id": self.regular, "month": month_after(self.month, -back), "qty": 100}, self.maker)
        self.plan.save_customer_forecast(*self.ctx, {"item_id": self.fg, "customer_id": self.regular, "month": self.month, "months": 2, "qty": 200}, self.maker)
        f = self.found()["FG"]
        self.assertEqual(f["customers"][0]["said_rate"], {"ok": True, "months": 3, "share": 0.8})
        self.assertEqual(f["next"][:3], [160, 160, 80])
        with self.assertRaisesRegex(ValueError, "quantity"):
            self.plan.save_customer_forecast(*self.ctx, {"item_id": self.fg, "customer_id": self.regular, "month": self.month, "qty": "nan"}, self.maker)

    def test_agreed_deliveries_shorten_the_wait_and_lower_the_stock(self) -> None:
        self.year()
        before = self.found()["RAW"]
        vendor = self.proc.create_vendor(*self.ctx, "V", "V")["id"]
        po = self.proc.create_po(*self.ctx, vendor, [{"item_id": self.raw, "qty": 2400, "unit_cost": 1}])
        self.proc.plan_deliveries(*self.ctx, po["id"], {"first_date": dt.date.today().isoformat(), "every": "week", "times": 16})
        after = self.found()["RAW"]
        self.assertEqual((before["lead"]["days"], after["lead"]["days"], after["lead_full"]["days"]), (30, 7, 30))
        self.assertLess(after["order_at"], before["order_at"] / 3)

    def test_applying_sets_the_levels_and_the_material_plan_follows(self) -> None:
        self.year(qty=365)
        self.plan.set_rule(*self.ctx, {"item_id": self.slow, "policy": "stock"}, self.maker)
        week = dt.date.today() + dt.timedelta(days=14)
        self.svc.set_forecast(*self.ctx, {"item_id": self.fg, "week": week.isoformat(), "qty": 7}, self.maker)
        self.ordered(self.irregular, self.slow, 5, 2)
        f = self.found()
        self.assertTrue(f["SLOW"]["chosen"] and f["SLOW"]["stocked"])
        self.assertEqual(self.plan.apply(*self.ctx, {}, self.maker), {"stock": 4, "order": 0})
        item = self.inv.get_item(self.tid, self.fg)
        self.assertAlmostEqual(float(item["reorder_level"]), f["FG"]["order_at"], places=1)
        params = {p["sku"]: p for p in self.svc.list_item_params(*self.ctx)}
        self.assertAlmostEqual(float(params["FG"]["safety_stock"]), f["FG"]["minimum"], places=1)
        self.assertEqual(params["FG"]["lead_time_days"], 4)  # kept
        weeks = [x for x in self.svc.list_forecasts(*self.ctx) if x["sku"] == "FG"]
        self.assertEqual((len(weeks), [x["qty"] for x in weeks if x["source"] == "manual"]), (13, [7.0]))
        self.assertAlmostEqual(sum(x["qty"] for x in weeks if x["source"] == "planner"), 365 / 30.4 * 7 * 12, delta=30)
        made = self.svc.run_mrp(*self.ctx, {"weeks": 6}, self.maker)["orders"]
        self.assertTrue({"FG", "SUB"} <= {o["sku"] for o in made})
        self.plan.set_rule(*self.ctx, {"item_id": self.fg, "policy": "order"}, self.maker)
        self.plan.apply(*self.ctx, {"items": [self.fg]}, self.maker)
        self.assertEqual([x["qty"] for x in self.svc.list_forecasts(*self.ctx) if x["sku"] == "FG"], [7.0])
        self.assertEqual(float(self.inv.get_item(self.tid, self.fg)["reorder_level"]), 0)
        with self.assertRaises(ValueError):
            self.plan.apply(*self.ctx, {"items": ["nope"]}, self.maker)

    def test_nothing_recorded_yet(self) -> None:
        plan = self.plan.plan(*self.ctx)
        self.assertEqual((plan["products"], plan["materials"], plan["months"]), ([], [], []))
        self.plan.save_settings(*self.ctx, {"months_needed": 9, "new_customer_pct": 0}, self.maker)
        self.assertEqual(self.plan.settings(*self.ctx), {"months_needed": 9, "new_customer_pct": 0, "cash_floor": 0})
        with self.assertRaises(ValueError):
            self.plan.save_settings(*self.ctx, {"months_needed": 13}, self.maker)


del ManufacturingCase

if __name__ == "__main__":
    unittest.main()
