from __future__ import annotations

import datetime as dt
import os
import tempfile
import unittest
from collections import defaultdict
from unittest import mock

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.planning import engines, scenarios
from packages.modules.planning.chance import Buyer, Material, Owed, Product, Sale
from packages.modules.planning.simulation import score
from tests.test_planning import PlanningCase
from tests.test_planning_risks import world
from tools import simulate_tapes


def day(n: int, cash: float = 0.0, out=()) -> dict:
    return {"day": (dt.date(2026, 1, 1) + dt.timedelta(days=n)).isoformat(), "figures": {"cash": cash}, "out": list(out)}


class TestGap(unittest.TestCase):
    def test_nothing_is_missing_when_goods_come_in_time(self) -> None:
        self.assertEqual(engines.gap(300, [(10, 600)], 0, 304.4, 50, 7), 0.0)

    def test_goods_that_come_too_late_leave_a_gap(self) -> None:
        # About 10 a day are used and 100 are here. 600 come on day 30, so on day 29 290 are needed and 50 must be left.
        self.assertAlmostEqual(engines.gap(100, [(30, 600)], 0, 10 * engines.DAYS_IN_MONTH, 50, 7), 50 + 290 - 100)

    def test_open_orders_count_at_twice_the_usual_pace_at_most(self) -> None:
        # 5,000 are ordered, but no more than 20 a day can be used: day 37 needs 740.
        self.assertAlmostEqual(engines.gap(100, [], 5000, 10 * engines.DAYS_IN_MONTH, 0, 7), 740 - 100)


class TestScore(unittest.TestCase):
    def test_only_weeks_that_have_passed_are_counted(self) -> None:
        days = [day(n, cash=n) for n in range(10)]  # only the first week can be checked: it ends on day 6, with 6 in the bank
        weeks = [{"low": 5, "middle": 6, "high": 7}, {"low": 0, "middle": 0, "high": 0}]
        self.assertEqual(score(days, [{"day": days[0]["day"], "weeks": weeks}], [])["cash"], {"tests": 1, "inside": 1})
        self.assertEqual(score(days, [{"day": days[0]["day"], "weeks": [{"low": 7, "middle": 8, "high": 9}]}], [])["cash"], {"tests": 1, "inside": 0})

    def test_warnings_that_came_true_and_shortages_nobody_warned_of(self) -> None:
        days = [day(n, out=["glue"] if n in (10, 11) else ["film"] if n == 20 else []) for n in range(40)]
        warned = [{"day": days[0]["day"], "materials": [("glue", days[7]["day"]), ("core", days[7]["day"])]}]
        self.assertEqual(score(days, [], warned)["materials"], {"warnings": 2, "right": 1, "ran_out": 2, "surprises": 1})


class TestSituations(unittest.TestCase):
    def setUp(self) -> None:
        product = Product("p", [10.0] * 13, 0.0, 100.0, 0.0, {"m": 2.0}, {"slit": 1.0}, [("a", 0.75), ("b", 0.25)], 0.0)
        glue = Material("m", 50.0, 5.0, 86.0, 0.0, [7.0], 0.0, 0.0, [(3, 400.0)], [0.0])._replace(supplier="s")
        self.world = world(products=[product], materials=[glue], buyers={"a": Buyer(30, [0.0]), "b": Buyer(30, [0.0])}, owed=[Owed("a", 500.0, 7)], orders=[Sale("SO-1", "a", "p", 10.0, 100.0, 8)], minutes={"slit": 2400.0})

    def test_no_change_gives_the_same_weeks(self) -> None:
        self.assertEqual(scenarios.alter(self.world), self.world)

    def test_a_customer_who_leaves_takes_only_their_own_share(self) -> None:
        w = scenarios.alter(self.world, stops="a")
        self.assertAlmostEqual(w.products[0].weekly[0], 2.5)
        self.assertEqual([c for c, _ in w.products[0].buyers], ["b"])
        self.assertEqual(w.orders[0].cancel, 1.0)
        self.assertEqual(self.world.products[0].weekly[0], 10.0)  # the real figures stay as they are

    def test_a_customer_who_doubles_adds_their_share(self) -> None:
        w = scenarios.alter(self.world, grows=("b", 1.0))
        self.assertAlmostEqual(w.products[0].weekly[0], 12.5)
        self.assertAlmostEqual(dict(w.products[0].buyers)["b"], 0.4)

    def test_only_the_named_customer_supplier_and_machine_change(self) -> None:
        w = scenarios.alter(self.world, late=60, customer="a", wait=21, supplier="s", down=2, centre="slit")
        self.assertEqual((w.buyers["a"].late, w.buyers["b"].late, w.materials[0].takes, w.down), ([60.0], [0.0], [28.0], {"slit": 2}))
        self.assertEqual(scenarios.alter(self.world, wait=21, supplier="other").materials, self.world.materials)

    def test_the_worst_come_first_and_pairs_are_two_different_troubles(self) -> None:
        r = scenarios.imagine(self.world, {"a": "Asha Traders", "b": "Bela Stores", "s": "Glue Works", "slit": "Slitter", "m": "Glue"})
        self.assertGreater(r["tried"], 15)
        harms = [s["harm"] for s in r["single"]]
        self.assertTrue(harms and harms == sorted(harms, reverse=True) and harms[-1] > 0)
        for p in r["pairs"]:
            one, other = p["title"].split(scenarios.TOGETHER)
            self.assertNotEqual(one, other)
        self.assertEqual(r, scenarios.imagine(self.world, {"a": "Asha Traders", "b": "Bela Stores", "s": "Glue Works", "slit": "Slitter", "m": "Glue"}))


class TestInvented(unittest.TestCase):
    KINDS = {"pays_later", "stops", "cancels", "grows", "slow_supplier", "short_delivery", "price_rise", "machine_stops", "bad_batch", "strike", "power_cuts", "rush", "lead"}

    def test_every_kind_of_trouble_comes_and_a_number_always_gives_the_same(self) -> None:
        for seed in range(1, 30):
            events = simulate_tapes.invent(seed, 92)
            self.assertEqual({e.kind for e in events}, self.KINDS)
            self.assertTrue(all(0 <= e[0] < 92 for e in events))
            self.assertEqual(events, simulate_tapes.invent(seed, 92))
        self.assertNotEqual(simulate_tapes.invent(1, 92), simulate_tapes.invent(2, 92))


class TestPlayed(unittest.TestCase):
    """Twelve days, played both ways in a new database."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.path = os.path.join(cls.folder.name, "played.db")
        cls.record = simulate_tapes.build(cls.path, 3, dt.date(2026, 9, 12), dt.date(2026, 9, 1))

    def test_every_day_is_there_both_ways(self) -> None:
        for way in ("planner", "old"):
            self.assertEqual([d["day"] for d in self.record[way]["days"]], [f"2026-09-{n:02d}" for n in range(1, 13)])

    def test_the_books_agree_after_all_of_it(self) -> None:
        for way in ("planner", "old"):
            books = self.record[way]["books"]
            self.assertTrue(books["balanced"])
            self.assertAlmostEqual(books["stock_account"], books["stock_value"], delta=1.0)

    def test_it_is_kept_marked_and_only_for_this_company(self) -> None:
        app = ERPApplication(AppConfig.from_env(db_path=self.path))
        self.addCleanup(app.db.close)
        company = app.tenancy.ensure_default_company("default")
        planning = app.services["planning"]
        self.assertIn("(Simulation)", company["name"])
        self.assertEqual(planning.was_simulated("default", company["id"]), {"played": True})
        self.assertEqual(planning.simulation("default", company["id"])["planner"]["totals"], self.record["planner"]["totals"])
        self.assertEqual(planning.simulation("default", "other"), {"played": False})

    def test_no_company_buys_and_says_no_at_the_same_time(self) -> None:
        for seed in range(4):
            life = mock.MagicMock(seed=seed, leads=0, price=defaultdict(float), user=defaultdict(str), items=defaultdict(str), k=())
            for n in range(3):
                simulate_tapes.Life.lead(life, n, won=n != 1)
            asked = [c.args[1].split(" asks")[0] for c in life.happened.call_args_list]
            self.assertEqual(len(set(asked)), 3)

    def test_an_existing_file_is_never_written_over(self) -> None:
        with self.assertRaises(SystemExit):
            simulate_tapes.build(self.path)


class TestOrdinaryCompany(PlanningCase):
    def test_nothing_is_shown_for_a_company_that_was_not_simulated(self) -> None:
        self.assertEqual(self.plan.was_simulated(*self.ctx), {"played": False})
        self.assertEqual(self.plan.simulation(*self.ctx), {"played": False})


if __name__ == "__main__":
    unittest.main()
