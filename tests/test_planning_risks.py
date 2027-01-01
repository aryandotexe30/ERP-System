from __future__ import annotations

import datetime as dt
import random
import unittest
from unittest import mock

from packages.modules.planning import chance, engines
from packages.modules.planning.chance import Buyer, Material, Owed, Product, Sale, World
from tests.test_planning import PlanningCase

QUIET = Product("p", [0.0] * 13, 0.0, 100.0, 0.0, {}, {}, [], 0.0)


def world(**more):
    values = {"cash": 1000.0, "products": [], "materials": [], "buyers": {}, "owed": [], "bills": [], "orders": [], "minutes": {}, "running": 0.0, "month_ends": [], "tax_weeks": []}
    return World(**{**values, **more})


class TestChance(unittest.TestCase):
    def test_a_few_payments_are_filled_up_with_typical_ones(self) -> None:
        self.assertEqual(chance.blend([5] * 12, [90] * 50), [5] * 12)
        self.assertEqual(chance.blend([5, 5], [40] * 10), [5, 5, 40, 40, 40, 40])
        self.assertAlmostEqual(chance.chance_over(chance.blend([5, 5], [40] * 10), 30), 4 / 6)

    def test_what_is_already_late_only_draws_later_cases(self) -> None:
        self.assertEqual({chance.draw([1, 5, 60, 61], u / 10, over=10) for u in range(10)}, {60, 61})
        self.assertEqual(chance.draw([1, 5], 0.0, over=10), 25)  # later than ever: at least two weeks more

    def test_moving_from_stock_to_order(self) -> None:
        # Sold in 10 of 12 months, and the three oldest drop out. All three new months must sell: (10.5 / 13) ** 3.
        found = chance.switch([1] * 9 + [0, 1, 0], needed=10)
        self.assertAlmostEqual(found["chance"], (10.5 / 13) ** 3)
        self.assertGreater(chance.switch([1] * 12, needed=10)["chance"], 0.99)
        self.assertFalse(chance.switch([1] * 11, needed=10)["ok"])

    def test_cancelling_starts_at_one_in_four_and_learns(self) -> None:
        self.assertEqual((chance.cancel_chance(0, 0), chance.cancel_chance(0, 16), chance.cancel_chance(5, 6)), (0.25, 0.05, 0.6))

    def test_orders_use_up_the_forecast_around_them(self) -> None:
        self.assertEqual(chance.consume([10, 10, 10, 10], [(1, 25)], reach=1), [0, 0, 5, 10])
        self.assertEqual(chance.consume([10, 10], [(0, 50)]), [0, 0])


class TestHabit(unittest.TestCase):
    """A customer who begins to pay late is seen from invoices that are still open, and luck alone doesn't count as a new habit."""
    usual = [(d, False) for d in (0, 3, 5, 2, 8, 4, 6, 1, 3, 5, 7, 2)]

    def test_open_invoices_show_a_new_habit(self) -> None:
        late = chance.habit([*self.usual, (30, True), (25, True), (20, True)], [5.0])
        self.assertEqual(len(late), 3)  # the payments before it no longer count
        self.assertGreaterEqual(min(late), 20 + 15)

    def test_paid_invoices_show_it_too(self) -> None:
        self.assertEqual(chance.habit([*self.usual, (30, False), (28, False), (33, False), (31, False), (35, False)], [5.0]), [28, 30, 31, 33, 35])

    def test_usual_lateness_and_few_payments_change_nothing(self) -> None:
        self.assertEqual(max(chance.habit([*self.usual, (6, False), (7, True), (5, True)], [5.0])), 8)
        few = chance.habit([(2, False), (3, False), (40, False)], [5.0])
        self.assertTrue({2, 3, 40} <= set(few))

    def test_luck_is_rarely_taken_for_a_habit(self) -> None:
        rng, alarms = random.Random(5), 0
        for _ in range(400):
            cases = [(rng.randint(0, 20), False) for _ in range(30)]
            alarms += len(chance.habit(cases, [5.0])) < chance.OWN
        self.assertLess(alarms, 400 * 0.02)


class TestPlay(unittest.TestCase):
    def test_earlier_misses_make_the_range_wider(self) -> None:
        plain = world(buyers={"a": Buyer(0, [0.0])}, owed=[Owed("a", 1000.0, 3)])
        cash = lambda w: chance.play(w, 400)["cash"][0]  # noqa: E731
        few, many = world(buyers=plain.buyers, owed=plain.owed, misses=[[-400.0]] * 3), world(buyers=plain.buyers, owed=plain.owed, misses=[[-400.0]] * 6)
        self.assertEqual(cash(few), cash(plain))  # too few forecasts to judge by
        self.assertLessEqual(cash(many)["low"], cash(plain)["low"] - 399)
        self.assertGreaterEqual(cash(many)["high"], cash(plain)["high"] + 399)

    def test_cash_follows_invoices_bills_and_running_costs(self) -> None:
        # 500 is due in a week and always comes 7 days late: week 2. 300 is paid in week 0 and 200 of running costs in week 4.
        r = chance.play(world(buyers={"b": Buyer(30, [7.0])}, owed=[Owed("b", 500.0, 7)], bills=[(-3, 300.0)], running=200.0, month_ends=[4]), runs=20)
        self.assertEqual([w["middle"] for w in r["cash"][:5]], [700, 700, 1200, 1200, 1000])
        self.assertEqual((r["lowest"]["middle"], r["received_30"]["middle"]), (700, 500))
        self.assertEqual((chance.chance_below(r["lowest_all"], 701), chance.chance_below(r["lowest_all"], 700)), (1.0, 0.0))

    def test_half_the_customers_payments_late_gives_about_half_the_chance(self) -> None:
        r = chance.play(world(cash=100.0, buyers={"b": Buyer(30, [0.0, 60.0])}, owed=[Owed("b", 500.0, 0)], bills=[(14, 300.0)]))
        self.assertAlmostEqual(chance.chance_below(r["lowest_all"], 0), 0.5, delta=0.06)

    def test_a_sale_uses_material_and_is_paid_after_the_terms(self) -> None:
        # 10 sold in week 1 at 100 with 18% GST: 1,180 comes 14 days after day 10, so in week 3. GST of 180 is paid in week 6.
        product = QUIET._replace(stock=4.0, uses={"m": 2.0}, tax=0.18)
        stock = Material("m", 12.0, 5.0, 0.0, 0.0, [7.0], 0.0, 0.0, [], [0.0])
        r = chance.play(world(products=[product], materials=[stock], buyers={"b": Buyer(14, [0.0])}, orders=[Sale("1", "b", "p", 10.0, 100.0, 8)], tax_weeks=[(6, 4)]), runs=5)
        self.assertEqual([round(r["cash"][w]["middle"]) for w in (2, 3, 6)], [1000, 2180, 2000])
        self.assertEqual((r["materials"]["m"]["chance"], r["late"]), (0.0, 0.0))

    def test_missing_material_and_a_busy_machine_hold_up_sales(self) -> None:
        orders = [Sale("1", "b", "p", 10.0, 100.0, 8)]
        stock = Material("m", 4.0, 5.0, 0.0, 0.0, [7.0], 0.0, 0.0, [(21, 6.0)], [0.0])
        r = chance.play(world(products=[QUIET._replace(uses={"m": 1.0})], materials=[stock], buyers={"b": Buyer(0, [0.0])}, orders=orders), runs=5)
        self.assertEqual((r["materials"]["m"]["chance"], r["materials"]["m"]["week"], r["late"], r["sales"]), (1.0, 1, 600.0, 1000.0))
        r = chance.play(world(products=[QUIET._replace(minutes={"c": 10.0})], buyers={"b": Buyer(0, [0.0])}, orders=orders, minutes={"c": 60.0}), runs=5)
        self.assertEqual((r["centres"]["c"]["chance"], r["late"]), (1.0, 400.0))
        r = chance.play(world(products=[QUIET._replace(minutes={"c": 10.0})], buyers={"b": Buyer(0, [0.0])}, orders=orders, minutes={"c": 600.0}, down={"c": 3}), runs=5)
        self.assertEqual((r["late"], r["sales"]), (1000.0, 1000.0))

    def test_an_order_that_is_cancelled_is_never_sent_and_the_same_figures_give_the_same_answer(self) -> None:
        w = world(products=[QUIET._replace(stock=50.0, weekly=[1.0] * 13, spread=0.3)], buyers={"b": Buyer(0, [0.0])}, orders=[Sale("1", "b", "p", 10.0, 100.0, 8, 1.0, True)])
        r = chance.play(w, runs=50)
        self.assertEqual(r, chance.play(w, runs=50))
        self.assertAlmostEqual(r["sales"], 1300, delta=60)

    def test_scores(self) -> None:
        self.assertEqual(chance.score_ranges([(1, 2, 3, 3), (1, 2, 3, 5)]), {"tests": 2, "inside": 1, "miss": 0.5})
        self.assertEqual(chance.score_months([(9, 5, 10), (10, 10, 10)]), {"tests": 2, "miss": 0.05, "plain": 0.25})
        steady = chance.score_switches([[1] * 20], 10)
        self.assertEqual((steady["tests"], steady["right"], steady["plain"]), (6, 6, 6))


class TestSecondSeason(unittest.TestCase):
    def test_a_season_is_seen_when_it_starts_the_second_time(self) -> None:
        self.assertEqual(engines.habit([5, 5, 0, 0, 0, 0, 0, 0, 0, 0, 4, 9, 5, 5]), engines.SEASONAL)
        self.assertNotEqual(engines.habit([5, 5, 0, 0, 0, 0, 0, 0, 0, 0, 4, 9, 0, 0]), engines.SEASONAL)  # it did not come back
        self.assertNotEqual(engines.habit([5, 0, 5, 0, 5, 0, 0, 5, 0, 0, 0, 5, 5, 0]), engines.SEASONAL)  # here and there
        self.assertEqual(engines.forecast([5, 5, 0, 0, 0, 0, 0, 0, 0, 0, 4, 9, 5, 5], seasonal=True)["next"][:2], [0, 0])


class TestOutlook(PlanningCase):
    def invoice(self, customer, amount, due_days, paid_after=None):
        """Due `due_days` from today. With `paid_after`, it was paid that many days after it was due."""
        fin, today = self.app.services["finance"], dt.date.today()
        due = today + dt.timedelta(days=due_days)
        i = fin.create_ar_invoice(*self.ctx, customer_id=customer, customer_name="X", lines=[{"description": "Goods", "qty": 1, "unit_price": amount, "tax_rate": 0}], issue_date=min(due, today).isoformat(), due_date=due.isoformat())
        if paid_after is not None:
            fin.record_payment(*self.ctx, "inbound", "customer", customer, amount, invoice_id=i["id"], payment_date=(due + dt.timedelta(days=paid_after)).isoformat())
        return i

    def test_a_late_payer_is_named_with_the_interest(self) -> None:
        for n in range(12):
            self.invoice(self.regular, 1000, -100 - n, paid_after=60)
        self.invoice(self.regular, 73000, 10)
        look = self.plan.outlook(*self.ctx)
        buyer = look["buyers"][0]
        self.assertEqual((buyer["owed"], buyer["late"], buyer["very_late"], buyer["interest"]), (73000, 60, 1.0, 1440))  # 73,000 x 12% x 60 / 365
        risk = next(r for r in look["risks"] if r["kind"] == "pay")
        self.assertEqual((risk["chance"], risk["cost"], risk["expected"]), (1.0, 1440, 1440))
        self.assertEqual(look["received_30"]["high"], 0)  # it comes after 70 days

    def test_an_open_invoice_later_than_ever_counts_before_any_money_comes(self) -> None:
        for n in range(3):
            self.invoice(self.regular, 1000, -100 - n, paid_after=5)
        late = lambda: self.plan._world(*self.ctx, self.plan.plan(*self.ctx))["world"].buyers[self.regular].late  # noqa: E731
        self.assertEqual(max(late()), 5)
        self.invoice(self.regular, 1000, -40)
        self.assertTrue(40 + 15 <= max(late()) <= 40 + 60)  # it waits for 40 days and isn't paid yet

    def test_invoices_are_seen_as_they_were_on_that_day(self) -> None:
        self.invoice(self.regular, 1000, -50, paid_after=30)
        today = dt.date.today()
        rows = lambda ago: self.plan._cases(*self.plan._payments(*self.ctx), (today - dt.timedelta(days=ago)).isoformat()).get(self.regular)  # noqa: E731
        self.assertEqual((rows(0), rows(40), rows(60)), ([(30, False)], [(10, True)], None))

    def test_own_bills_are_expected_when_they_are_usually_paid(self) -> None:
        fin, today = self.app.services["finance"], dt.date.today()
        for n in range(11):
            due = today - dt.timedelta(days=40 + n)
            bill = fin.create_ap_bill(*self.ctx, self.regular, "X", [{"description": "Glue", "qty": 1, "unit_price": 100, "tax_rate": 0}], bill_date=due.isoformat(), due_date=due.isoformat())
            if n < 10:
                fin.record_payment(*self.ctx, "outbound", "vendor", self.regular, 100, bill_id=bill["id"], payment_date=(due + dt.timedelta(days=12)).isoformat())
        world = self.plan._world(*self.ctx, self.plan.plan(*self.ctx))["world"]
        self.assertEqual(world.bills, [(-50.0 + 12, 100.0)])

    def test_large_order_risk_goes_when_it_is_firm(self) -> None:
        self.year(qty=10)
        self.ordered(self.irregular, self.fg, 500, 0, deliver=False)
        kinds = lambda: {r["kind"] for r in self.plan.outlook(*self.ctx)["risks"]}  # noqa: E731
        self.assertIn("cancel", kinds())
        self.app.db.execute("UPDATE sales_orders SET non_cancellable = 1")
        self.assertNotIn("cancel", kinds())

    def test_changes_since_the_last_day(self) -> None:
        self.assertIsNone(self.plan.outlook(*self.ctx)["since"])
        self.app.db.execute("UPDATE plan_days SET day = '2020-01-01'")
        self.plan.save_settings(*self.ctx, {"cash_floor": 1e9}, self.maker)
        look = self.plan.outlook(*self.ctx)
        self.assertEqual((look["since"], [(c["title"], c["was"], c["chance"]) for c in look["changes"]]), ("2020-01-01", [("Cash falls below your limit", None, 1.0)]))

    def test_what_if_changes_only_what_was_asked(self) -> None:
        self.invoice(self.regular, 5000, 10)
        same = self.plan.what_if(*self.ctx, {})
        self.assertEqual(same["now"], same["then"])
        late = self.plan.what_if(*self.ctx, {"late_days": "80", "customer": self.regular})
        self.assertEqual((late["now"]["received_30"], late["then"]["received_30"]), (5000, 0))
        for wrong in ({"sales": "many"}, {"sales": "-101"}, {"customer": "nobody"}):
            with self.assertRaises(ValueError):
                self.plan.what_if(*self.ctx, wrong)

    def test_ai_explains_and_its_figures_are_checked(self) -> None:
        user = self.app.auth.get_user(self.ctx[0], self.maker)
        with self.assertRaises(ValueError):
            self.plan.ask(*self.ctx, user, {})
        self.invoice(self.regular, 5000, 10)
        reply = {"answer": "Customers owe ₹5,000, and ₹9,999 is lost.", "points": [], "first_steps": ["Call them"], "what_ifs": [{"title": "Late", "sales": 0, "prices": 0, "costs": 0, "late_days": 900, "wait_days": 0, "down_weeks": 0}]}
        fake = mock.Mock(why_not=lambda *_: "", ask=lambda *_, **__: reply)
        with mock.patch.dict(self.app.services, {"ai": fake}), mock.patch("packages.modules.planning.explain.threading.Thread") as thread:
            started = self.plan.ask(*self.ctx, user, {"question": "Why?"})
            self.plan._run(*thread.call_args.kwargs["args"])
        done = self.plan.answer(*self.ctx, user["id"], started["id"])
        self.assertEqual((done["status"], done["result"]["answer"]["unknown"], done["result"]["what_ifs"][0]["values"]["late_days"]), ("done", ["₹9,999"], 365))
        with self.assertRaises(KeyError):
            self.plan.answer(*self.ctx, "someone else", started["id"])


del PlanningCase

if __name__ == "__main__":
    unittest.main()
