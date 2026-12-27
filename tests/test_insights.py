from __future__ import annotations

import datetime as dt
import json
import threading
from decimal import Decimal

from packages.modules.insights.explain import unknown_figures
from packages.modules.insights.periods import compared_with, months_in, rs
from tests.test_business_flows import FlowCase


def on(month, day=10):
    return dt.date(2026, month, day).isoformat()


class TestInsights(FlowCase):
    """Each figure is worked out by hand here. Entries are moved to fixed dates, long past, so the day the test runs does not matter."""

    MAY = ("2026-05-01", "2026-05-31")

    def setUp(self) -> None:
        super().setUp()
        self.svc = self.app.services["insights"]

    def move(self, day) -> None:
        """Gives everything entered since the last call this date."""
        for table, columns in (("fin_journals", ("entry_date",)), ("fin_ar_invoices", ("issue_date", "due_date"))):
            for column in columns:
                self.app.db.execute(f"UPDATE {table} SET {column} = ? WHERE tenant_id = ? AND {column} >= '2026-07'", (day, self.tid))
        self.app.db.execute("UPDATE inv_stock_ledger SET created_at = ? WHERE tenant_id = ? AND created_at >= '2026-07'", (day + "T06:00:00+00:00", self.tid))

    def sell(self, qty, price, item=None, cust=None):
        order = self.sales.create_sales_order(*self.k, cust or self.cust, [{"item_id": item or self.item, "qty": qty, "unit_price": price}], warehouse_id=self.wh)
        return self.sales.deliver_and_invoice(*self.k, order["id"], self.wh)["invoice"]

    def spend(self, code, amount) -> None:
        self.fin.record_expense(*self.k, code, amount, "Cost")

    def exact(self, r) -> None:
        """The parts add up to the ledger's own profit, to the paisa."""
        booked = self.app.services["reports"].profit(*self.k, r["start"], r["end"])
        self.assertEqual((r["net"], r["sales"]), (booked["net"], booked["revenue"]))
        self.assertAlmostEqual(sum(p["earned"] for p in r["parts"]) - sum(c["amount"] for c in r["costs"]), r["net"], places=2)
        self.assertTrue(r["areas"]["cash"]["agrees"])
        if r["compared"]:
            self.assertAlmostEqual(sum(b["amount"] for b in r["bridge"]), r["net"] - r["compared"]["net"], places=2)

    def test_a_loss_is_explained_and_the_plan_covers_it(self) -> None:
        self.inv.record_manual_movement(*self.k, self.item, self.wh, 100, unit_cost=100, movement_type="opening")
        self.move(on(3))
        self.sell(20, 200)  # earns 20 x 100 = 2,000
        self.spend("6100", 500)
        self.move(on(4))
        self.sell(30, 90)  # below cost: 30 x -10 = -300
        self.spend("6100", 3000)
        self.move(on(5))
        r = self.svc.review(*self.k, *self.MAY)
        self.exact(r)
        self.assertEqual((r["compared"]["net"], r["net"]), (1500, -3300))
        self.assertEqual({b["key"]: b["amount"] for b in r["bridge"]}, {"volume": 1000, "price": -3300, "6100": -2500})
        self.assertEqual({a["key"]: a["monthly"] for a in r["actions"]}, {"price_fell": 3300, "running_6100": 2500})  # the 300 below cost is too small to list on its own
        self.assertEqual((r["plan"]["gap"], r["plan"]["covered"], r["plan"]["left"], r["plan"]["extra_sales"]), (3300, 3300, 0, None))
        self.assertIn("makes the loss bigger", r["reason"])
        self.assertIsNone(r["break_even"]["needed_month"])
        self.assertIn("You lost ₹3,300. That is ₹4,800 worse than April 2026.", r["headline"])

    def test_each_product_is_in_one_action_and_break_even_is_right(self) -> None:
        bolt = self.inv.create_item(*self.k, "BOLT", "Bolt", selling_price=100)["id"]
        self.inv.record_manual_movement(*self.k, self.item, self.wh, 200, unit_cost=100, movement_type="opening")
        self.inv.record_manual_movement(*self.k, bolt, self.wh, 200, unit_cost=60, movement_type="opening")
        self.move(on(3))
        self.sell(50, 200)
        self.sell(50, 100, bolt)
        self.spend("6000", 2000)
        self.move(on(4))
        self.sell(50, 180)  # price fell by 20 on 50: 1,000
        self.sell(100, 40, bolt)  # 20 below cost on 100: 2,000 lost, and also a lower price
        self.spend("6000", 1000)
        self.move(on(5))
        r = self.svc.review(*self.k, *self.MAY)
        self.exact(r)
        self.assertEqual({a["key"]: a["monthly"] for a in r["actions"]}, {"below_cost": 2000, "price_fell": 1000})
        # sales 13,000, direct cost 11,000, so 2,000 / 13,000 of each rupee is left for running costs of 1,000
        self.assertEqual((r["net"], r["break_even"]["needed_month"], r["break_even"]["room"]), (1000, 6500, 50))
        same = self.svc.what_if(*self.k, *self.MAY, {})
        self.assertEqual((same["profit"], same["change"]), (1000, 0))
        # 13,000 x 1.1 x 0.9 - 11,000 x 0.9 - 1,000 x 1.5
        self.assertEqual(self.svc.what_if(*self.k, *self.MAY, {"price": "10", "volume": "-10", "running": 50})["profit"], 1470)
        for bad in ("x", "nan", -200):
            with self.assertRaises(ValueError):
                self.svc.what_if(*self.k, *self.MAY, {"price": bad})

    def test_returns_untraced_sales_and_other_parts_stay_in_the_total(self) -> None:
        self.inv.record_manual_movement(*self.k, self.item, self.wh, 100, unit_cost=100, movement_type="opening")
        self.move(on(3))
        self.sell(10, 200)
        self.move(on(4))
        sold = self.sell(10, 200)
        self.sales.process_rma(*self.k, self.cust, self.item, self.wh, 2, invoice_id=sold["id"])
        self.sales.sync_pos_batch(*self.k, self.wh, [self.bill("p1", 1)])
        self.fin.create_ar_invoice(*self.k, self.cust, "Customer", [{"description": "Advice", "qty": 1, "unit_price": 700, "tax_rate": 18}])
        self.fin.create_ar_invoice(*self.k, self.cust, "Customer", [{"description": "Trip", "qty": 1, "unit_price": 900, "account_code": "4100"}], ref_type="fleet_trip", ref_id="t")
        self.fin.record_expense(*self.k, "6300", 1500, "Diesel", ref_type="fleet_expense", ref_id="f")
        self.move(on(5))
        r = self.svc.review(*self.k, *self.MAY)
        self.exact(r)
        self.assertEqual({p["key"]: p["earned"] for p in r["parts"]}, {"products": 1600, "transport": -600})
        self.assertEqual([(i["qty"], i["sales"], i["cost"]) for i in r["areas"]["products"]["rows"]], [(9, 1800, 900)])
        self.assertEqual({b["key"]: b["amount"] for b in r["bridge"]}, {"volume": -100, "untraced": 700, "transport": -600})
        self.assertIn("part_transport", [a["key"] for a in r["actions"]])
        self.assertEqual(sum(c["sales"] for c in r["areas"]["customers"]["rows"]), 1800)

    def test_costs_not_entered_are_pointed_out(self) -> None:
        for month in (2, 3, 4):
            self.spend("6000", 1000 * month)
            self.move(on(month))
        self.inv.record_manual_movement(*self.k, self.item, self.wh, 100, unit_cost=100, movement_type="opening")
        self.sell(50, 200)
        self.move(on(5))
        r = self.svc.review(*self.k, *self.MAY)
        self.assertEqual((r["net"], r["likely_net"], r["break_even"]["running_month"]), (5000, 2000, 3000))  # the usual is the middle of 2, 3 and 4 thousand
        self.assertEqual(r["cautions"][0]["key"], "missing")
        self.assertIsNone(r["compared"])
        self.assertEqual(self.svc.review(*self.k, "2026-05-01", "2026-05-20")["likely_net"], None)

    def test_stopped_customers_buying_rates_and_idle_stock(self) -> None:
        other = self.sales.create_customer(*self.k, "C2", "Rao Stores", state_code="29")["id"]
        self.buy(20, 100)
        self.sell(10, 200, cust=other)
        self.move(on(4))
        self.buy(10, 130)
        self.sell(5, 200)
        self.move(on(5))
        r = self.svc.review(*self.k, *self.MAY)
        self.exact(r)
        self.assertEqual({a["key"]: a["monthly"] for a in r["growth"]}["win_back"], 1000)
        row = r["areas"]["buying"]["rows"][0]
        self.assertEqual((row["rate_before"], row["rate"], row["rise"], row["effect"]), (100, 130, 30, 300))
        self.assertTrue(any("Rao Stores" in p for p in r["areas"]["customers"]["points"]))
        stock = r["areas"]["stock"]
        self.assertEqual((stock["value"], stock["idle"]), (self.balance("1200"), self.balance("1200")))  # nothing used for 90 days
        self.assertIn("past its due date", r["areas"]["customers"]["points"][0])

    def test_orders_waiting_show_what_they_will_earn(self) -> None:
        bolt = self.inv.create_item(*self.k, "BOLT", "Bolt", selling_price=100)["id"]
        self.inv.record_manual_movement(*self.k, self.item, self.wh, 50, unit_cost=100, movement_type="opening")
        line = lambda item, qty, price: self.sales.create_sales_order(*self.k, self.cust, [{"item_id": item, "qty": qty, "unit_price": price}], warehouse_id=self.wh, reserve_stock=False)["id"]  # noqa: E731
        good, bad, unknown = line(self.item, 5, 200), line(self.item, 10, 80), line(bolt, 1, 100)
        self.app.db.execute("UPDATE sales_order_lines SET promised_date = ? WHERE order_id = ?", ((dt.date.today() - dt.timedelta(days=3)).isoformat(), good))
        area = self.svc.review(*self.k, *self.MAY)["areas"]["orders"]
        self.assertEqual({o["id"]: (o["value"], o["profit"], o["late_days"]) for o in area["rows"]}, {good: (1000, 500, 3), bad: (800, -200, 0), unknown: (100, None, 0)})
        self.assertEqual(len(area["points"]), 3)  # late, at a loss, cost not known

    def test_an_empty_company_and_wrong_dates(self) -> None:
        r = self.svc.review(*self.k, *self.MAY)
        self.assertEqual((r["net"], r["headline"], r["actions"], r["plan"]), (0, "Nothing was entered in this period.", [], None))
        for dates in (("", ""), ("2026-05-02", "2026-05-01"), ("2999-01-01", "2999-01-31")):
            with self.assertRaises(ValueError):
                self.svc.review(*self.k, *dates)

    def test_fair_periods(self) -> None:
        d = dt.date
        self.assertEqual(compared_with(d(2026, 9, 1), d(2026, 11, 30)), (d(2026, 6, 1), d(2026, 8, 31)))
        self.assertEqual(compared_with(d(2026, 3, 1), d(2026, 3, 30)), (d(2026, 2, 1), d(2026, 2, 28)))
        self.assertEqual(compared_with(d(2026, 11, 5), d(2026, 11, 20)), (d(2026, 10, 20), d(2026, 11, 4)))
        self.assertEqual(compared_with(d(2028, 2, 1), d(2028, 2, 29), "year"), (d(2027, 2, 1), d(2027, 2, 28)))
        self.assertEqual(months_in(d(2026, 1, 1), d(2026, 3, 31)), Decimal(3))
        self.assertEqual([rs(v) for v in (0, 999.5, -1234567, 100000)], ["₹0", "₹1,000", "−₹12,34,567", "₹1,00,000"])

    # ── AI ────────────────────────────────────────────────────────────────
    def test_ai_explains_and_a_made_up_figure_is_marked(self) -> None:
        figures = {"net": -3300.0, "share": 17.3, "text": "Rent of ₹1,20,000"}
        self.assertEqual(unknown_figures("You lost ₹3,300, or 17.3%. Rent was ₹1.2 lakh.", figures), [])
        self.assertEqual(unknown_figures("You lost ₹3,400, or 18%. Save ₹2 lakh. 5 lakh more.", figures), ["₹3,400", "18%", "₹2 lakh", "5 lakh"])

        user = self.app.auth.get_user(self.tid, self.app.auth.create_user(self.tid, "o@t.t", "Owner", "Owner@12345", roles=["Admin"])["id"])
        ask = {"start": self.MAY[0], "end": self.MAY[1], "question": "Can I save ₹9,999?"}
        with self.assertRaisesRegex(ValueError, "isn't connected"):
            self.svc.ask(*self.k, user, ask)
        self.spend("6100", 3000)
        self.move(on(5))
        seen = []

        class Ai:
            actor = staticmethod(lambda u: u)
            why_not = staticmethod(lambda *_: "")

            def ask(self, tid, who, purpose, instructions, material, schema=None):
                seen.append(json.loads(material))
                return {"answer": "You lost ₹3,000.", "points": ["Rent is ₹9,999."], "first_steps": []}

        self.svc.services = {**self.svc.services, "ai": Ai()}
        answer_id = self.svc.ask(*self.k, user, ask)["id"]
        for t in threading.enumerate():
            if t.name == "insights-ask":
                t.join(10)
        done = self.svc.answer(*self.k, user["id"], answer_id)
        self.assertEqual((done["status"], done["result"]["answer"]["unknown"], done["result"]["points"][0]["unknown"]), ("done", [], ["₹9,999"]))
        self.assertEqual(seen[0]["question"], ask["question"])
        with self.assertRaises(KeyError):
            self.svc.answer(*self.k, "someone-else", answer_id)

    def test_only_people_who_see_the_accounts(self) -> None:
        for role, status in (("CFO", 200), ("SalesExecutive", 403)):
            token = self.app.auth.issue_jwt(self.app.auth.create_user(self.tid, f"{role}@t.t", role, "Password@1", roles=[role]))
            code, _, raw = self.app.handle_api("GET", "/api/v1/insights/review", {"start": self.MAY[0], "end": self.MAY[1]}, {"Authorization": f"Bearer {token}"}, None)
            self.assertEqual(code, status, raw)


del FlowCase
