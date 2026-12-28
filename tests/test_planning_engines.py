from __future__ import annotations

import math
import random
import unittest

from packages.modules.planning import engines as e
from packages.modules.planning.engines import Stage


class TestHabits(unittest.TestCase):
    def test_how_customers_buy(self) -> None:
        season = [0, 0, 0, 5, 9, 12, 8, 0, 0, 0, 0, 0]
        for months, wanted in (
            ([5, 5], e.NEW), ([100] * 14, e.REGULAR), ([100, 0, 90, 110, 100, 0, 95, 100, 100, 90, 100, 100], e.REGULAR),
            ([2000, 0, 0, 0, 0, 0, 0, 1500, 0, 0, 0, 0], e.OCCASIONAL), ([100] * 9 + [0] * 3, e.STOPPED), (season * 2, e.SEASONAL), (season, e.OCCASIONAL),
            ([30] * 24, e.REGULAR),
        ):
            self.assertEqual(e.habit(months), wanted, months)

    def test_direction_needs_a_clear_change(self) -> None:
        self.assertEqual(e.direction([100, 105, 110, 116, 121, 127, 130, 136, 141, 147, 150, 156])["way"], "growing")
        self.assertEqual(e.direction([100, 97, 90, 88, 80, 78, 70, 66])["way"], "shrinking")
        self.assertEqual(e.direction([100, 80, 120, 95, 110, 85, 105, 98])["way"], "steady")
        self.assertEqual(e.direction([1, 2, 3])["way"], "unknown")
        rng = random.Random(3)  # noise alone is rarely called a trend
        wrong = sum(e.direction([rng.gauss(100, 20) for _ in range(12)])["way"] != "steady" for _ in range(400))
        self.assertLess(wrong, 24)


class TestForecast(unittest.TestCase):
    def test_growth_goes_on_and_is_then_held(self) -> None:
        f = e.forecast([100 + 10 * i for i in range(12)])
        self.assertEqual((f["method"], f["trust"]), ("growth over the last year", "good"))
        self.assertEqual([round(v) for v in f["next"][:5]], [220, 230, 240, 240, 240])
        self.assertTrue(all(v >= 0 for v in e.forecast([max(0, 100 - 11 * i) for i in range(12)])["next"]))

    def test_season_needs_two_years_and_then_finds_the_peak(self) -> None:
        year = [10, 10, 10, 10, 10, 40, 80, 40, 10, 10, 10, 10]
        self.assertNotEqual(e.forecast(year + year[:10])["method"], "same months of earlier years")
        f = e.forecast(year * 2)
        self.assertEqual(f["method"], "same months of earlier years")
        self.assertEqual([round(v) for v in f["next"]], year)
        bigger = e.forecast(year + [2 * q for q in year])["next"]
        self.assertAlmostEqual(bigger[6], 160)

    def test_steady_noise_uses_an_average(self) -> None:
        rng = random.Random(5)
        plain = sum(e.forecast([rng.gauss(100, 15) for _ in range(24)])["method"].startswith("average") for _ in range(100))
        self.assertGreater(plain, 80)

    def test_too_little_history_says_so(self) -> None:
        f = e.forecast([30, 60])
        self.assertEqual((f["ok"], f["next"][0], f["trust"]), (False, 45.0, "rough"))
        self.assertFalse(e.forecast([])["ok"])

    def test_each_forecast_sees_only_the_past(self) -> None:
        f = e.forecast([100] * 11 + [400])
        self.assertAlmostEqual(f["misses"][-1], 300)

    def test_adding_customers_lets_misses_cancel(self) -> None:
        a = {"next": [10.0] * 12, "misses": [5.0, -5.0, 5.0]}
        b = {"next": [20.0] * 12, "misses": [-5.0, 5.0, -5.0]}
        both = e.together([a, b])
        self.assertEqual((both["next"][0], both["spread"], both["tested"]), (30.0, 0.0, 3))
        self.assertAlmostEqual(e.together([a, {**b, "misses": [3.0]}])["spread"], math.sqrt((25 + 25 + 64) / 3))
        self.assertEqual(e.together([])["next"], [0] * 12)

    def test_what_they_say_against_what_they_buy(self) -> None:
        got = e.hit_rate({"a": 100, "b": 100, "c": 100, "d": 100}, {"a": 90, "b": 80, "c": 70})
        self.assertEqual((got["ok"], got["months"], got["share"]), (True, 3, 0.8))
        self.assertFalse(e.hit_rate({"a": 100}, {"a": 90})["ok"])


class TestStock(unittest.TestCase):
    def test_the_three_products_of_the_recording(self) -> None:
        fast, monthly, now_and_then = [500] * 12, [40, 30, 0, 45, 38, 50, 42, 37, 0, 41, 39, 44], [0, 0, 6, 0, 0, 0, 0, 9, 0, 0, 0, 4]
        self.assertEqual([e.policy(m)["policy"] for m in (fast, monthly, now_and_then)], ["stock", "stock", "order"])
        self.assertEqual(e.policy([50] * 5)["policy"], "order")
        self.assertEqual([e.policy([50] * 5 + [0] * n)["policy"] for n in (1, 2)], ["stock", "order"])  # 5 of 6 are needed, then 6 of 7

    def test_a_large_order_no_one_else_would_use(self) -> None:
        self.assertTrue(e.one_off(2000, 100))
        self.assertFalse(e.one_off(250, 100))

    def test_lead_time_is_the_slowest_material_plus_making(self) -> None:
        s = {"fg": Stage("Tape", 5, ("jumbo", "core")), "jumbo": Stage("Jumbo", 3, ("film", "glue", "a", "b", "c")), "core": Stage("Core", 7, stocked=True), "film": Stage("Film", 180),
             "glue": Stage("Glue", 120, stocked=True), "a": Stage("A", 90), "b": Stage("B", 60), "c": Stage("C", 7)}
        full = e.lead_time(s, "fg", use_stock=False)
        self.assertEqual((full["days"], [c["name"] for c in full["chain"]]), (188, ["Film", "Jumbo", "Tape"]))
        s["film"] = s["film"]._replace(stocked=True)
        self.assertEqual(e.lead_time(s, "fg", use_stock=True)["days"], 98)
        s["film"] = Stage("Film", 1, ("fg",))
        with self.assertRaisesRegex(ValueError, "contains itself"):
            e.lead_time(s, "fg", use_stock=False)

    def test_minimum_stock_by_hand(self) -> None:
        month = e.DAYS_IN_MONTH
        m = e.minimum([100.0] * 12, 20, 4 * month, varies=0, new_share=0.1)
        self.assertAlmostEqual(m["during"], 400)
        self.assertAlmostEqual(m["safety"], 1.645 * 20 * 2)
        self.assertAlmostEqual(m["minimum"], 65.8 + 10)
        self.assertAlmostEqual(m["order_at"], 475.8)
        late = e.minimum([100.0] * 12, 0, month, varies=month / 2)
        self.assertAlmostEqual(late["safety"], 1.645 * 50)

    def test_stock_rises_before_the_season(self) -> None:
        coming = [10.0, 10.0, 90.0] + [10.0] * 9
        self.assertGreater(e.minimum(coming, 5, 45)["per_month"], e.minimum(coming, 5, 20)["per_month"])

    def test_the_minimum_really_lasts_in_95_of_100_lead_times(self) -> None:
        rng = random.Random(11)
        m = e.minimum([1000.0] * 12, 150, e.DAYS_IN_MONTH)
        out = sum(rng.gauss(1000, 150) > m["order_at"] for _ in range(4000))
        self.assertAlmostEqual(out / 4000, 0.05, delta=0.015)


if __name__ == "__main__":
    unittest.main()
