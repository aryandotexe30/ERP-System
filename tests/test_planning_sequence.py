from __future__ import annotations

import datetime as dt
import random
import unittest
from itertools import permutations

from packages.modules.planning.sequence import PATIENCE, Centre, Job, NoTime, Shop, reject_rate
from tests.test_planning import PlanningCase

SWAP = {("Clear", "Brown"): 30, ("Brown", "Clear"): 30}


def coating(days=5, **more):
    return {"c": Centre("Coating", 1, [480.0] * days, 10.0, ("clear", "Clear"), SWAP)._replace(**more)}


def job(key, family, minutes, due, **more):
    return Job(key, family.lower(), "c", minutes, 30, family, due=due, **{"promised": 1000.0, "worth": 1000.0, **more})


class TestSequence(unittest.TestCase):
    def test_ten_changeovers_become_one_without_a_late_order(self) -> None:
        """The case from the recording: ten changeovers of 30 minutes are five hours a day."""
        jobs = [job(str(n), "Brown" if n % 2 else "Clear", 15, 0) for n in range(11)]
        shop = Shop(jobs, coating())
        as_it_comes = shop.describe({"c": [str(n) for n in range(11)]})
        self.assertEqual((as_it_comes["changes"], as_it_comes["lost"], as_it_comes["waits"]), ({"c": 10}, {"c": 300}, 0))
        best = shop.describe(shop.best())
        self.assertEqual((best["changes"], best["lost"], best["waits"]), ({"c": 1}, {"c": 30}, 0))
        self.assertEqual(best["lost_cost"], 300)

    def test_grouping_over_days_shows_the_stock_it_builds(self) -> None:
        # Clear and brown are each needed every day. All clear first: brown is late. Date order: a change every day but the first.
        jobs = [job(f"{f}{d}", f, 100, d) for d in range(4) for f in ("Clear", "Brown")]
        shop = Shop(jobs, coating())
        dates, best, one = (shop.describe(o) for o in (shop.by_date(), shop.best(), shop.campaigns()))
        self.assertEqual((dates["waits"], best["waits"]), (0, 0))
        self.assertLess(best["lost"]["c"], dates["lost"]["c"])
        self.assertGreater(best["early"], 0)
        self.assertLess(best["cost"], dates["cost"])
        self.assertEqual(one["changes"], {"c": 1})

    def test_a_promise_is_never_broken_to_save_machine_time(self) -> None:
        jobs = [job("a", "Clear", 400, 0), job("b", "Brown", 400, 1), job("c", "Clear", 400, 2)]
        shop = Shop(jobs, coating())
        self.assertEqual(shop.best(), {"c": ["a", "b", "c"]})  # a, c, b would save a changeover and make b a day late

    def test_one_late_order_is_better_than_two(self) -> None:
        # The large one can't be in time. Done first, as its value asks, it would make the small one late as well.
        jobs = [job("large", "Clear", 900, 0, promised=1000.0), job("small", "Clear", 400, 0, promised=900.0)]
        shop = Shop(jobs, coating())
        self.assertEqual(shop.best(), {"c": ["small", "large"]})
        self.assertEqual(shop.judge(shop.best())[0], 1000 * (2 + 3))
        over = Shop([j._replace(missed=True) for j in jobs], coating())  # both days are over: only the waiting counts
        self.assertEqual(over.judge({"c": ["small", "large"]})[0], 2000)
        self.assertEqual(shop.describe(shop.best())["waits"], 2000)  # the days shown are the real ones

    def test_a_free_machine_takes_work_that_can_start(self) -> None:
        jobs = [job("urgent", "Brown", 240, 0, ready=2.0), *(job(f"can{n}", "Clear", 200, 3) for n in range(3))]
        for patience in PATIENCE:
            shop = Shop(jobs, coating())
            order = shop.by_urgency(patience)
            self.assertEqual((sorted(order["c"]), order["c"][-1]), (["can0", "can1", "can2", "urgent"], "urgent"))
        two = [Job("jumbo", "j", "c", 240, 30, "Brown"), Job("out", "o", wait=2.0, after=("jumbo",)), job("tape", "Brown", 100, 4, after=("out",))]
        self.assertEqual(Shop(two, coating()).by_urgency(1), {"c": ["jumbo", "tape"], "": ["out"]})

    def test_dear_stock_is_not_made_early_to_save_a_cheap_changeover(self) -> None:
        # 10 rupees of machine time against 9 days of interest at 12% on ten lakh: 2,959.
        def order(worth):
            jobs = [job("a", "Clear", 60, 0), job("b", "Brown", 60, 1), job("c", "Clear", 60, 9, worth=worth)]
            return Shop(jobs, coating(10, rate=1.0)).best()["c"]
        self.assertEqual((order(1e6), order(100.0)), (["a", "b", "c"], ["a", "c", "b"]))

    def test_it_finds_the_best_of_every_possible_order(self) -> None:
        rng = random.Random(3)
        for _ in range(25):
            jobs = [job(str(n), rng.choice(("Clear", "Brown", "Masking")), rng.randint(40, 300), rng.randint(0, 3), promised=rng.choice((0.0, 500.0, 2000.0)), at_risk=50.0, worth=rng.randint(100, 50000)) for n in range(6)]
            shop = Shop(jobs, coating())
            least = min(shop.judge({"c": list(p)}) for p in permutations(shop.jobs))
            found = shop.judge(shop.best())
            self.assertEqual(found[0], least[0])
            self.assertLessEqual(found[1], least[1] * 1.05 + 1)

    def test_slitting_waits_for_coating_and_for_material(self) -> None:
        centres = {**coating(), "s": Centre("Slitting", 1, [480.0] * 5)}
        jobs = [Job("jumbo", "j", "c", 240, 30, "Brown", ready=1.0), Job("tape", "t", "s", 480, 0, after=("jumbo",), due=1, promised=100.0)]
        shop = Shop(jobs, centres)
        times = shop.run(shop.best())
        self.assertEqual([round(v, 3) for v in times["jumbo"][:3]], [1.0, 1.5, 30])  # washed on day 0, before the material came
        self.assertEqual([round(v, 3) for v in times["tape"][:2]], [1.5, 2.5])
        self.assertEqual(shop.judge(shop.best())[0], 400)  # one day late, and a broken promise counts as three more

    def test_work_that_waits_for_material_does_not_hold_up_the_machine(self) -> None:
        shop = Shop([job("a", "Clear", 400, 0, ready=3.0), job("b", "Clear", 400, 1)], coating())
        self.assertEqual(shop.best(), {"c": ["b", "a"]})

    def test_a_new_enquiry_goes_where_it_holds_up_nobody(self) -> None:
        jobs = [job("a", "Clear", 400, 0), job("b", "Clear", 400, 1), Job("x", "clear", "c", 300, 30, "Clear"), Job("y", "clear", "c", 60, 30, "Clear"), Job("ask", "ask", after=("x", "y"), due=0, delivery=True)]
        shop = Shop(jobs, coating())
        self.assertEqual(sorted(shop.only_for("ask")), ["ask", "x", "y"])
        self.assertEqual(shop.fit_in({"c": ["a", "b"]}, shop.only_for("ask"))["c"], ["y", "a", "b", "x"])  # 60 minutes fit before a on the first day, 300 would make it late

    def test_stock_does_not_interrupt_a_late_order_unless_it_runs_out(self) -> None:
        def shop(empty, ready=0.0, rate=10.0):
            late = [job(f"late{n}", "Brown", 400, 0, ready=ready if n else 0.0) for n in range(4)]
            return Shop([*late, job("tape", "Clear", 5, None, promised=0.0), Job("shelf", "shelf", after=("tape",), due=1, at_risk=5000.0, empty=empty, delivery=True)], coating(9, rate=rate, last=("brown", "Brown")))
        calm = shop(8)  # the minimum is touched on day 1, but the shelf is not empty before day 8
        self.assertEqual(calm.best()["c"][-1], "tape")
        self.assertEqual(calm.goes_first(calm.best()), {})
        bare = shop(1)
        self.assertLess(bare.best()["c"].index("tape"), 4)
        self.assertEqual(bare.goes_first(bare.best()), {"tape": "shelf"})
        gap = shop(8, ready=3.0)  # the rest of the late order has no material for days, so nothing is interrupted
        self.assertEqual(gap.goes_first(gap.best()), {"tape": "waiting"})

    def test_closed_days_two_machines_and_work_done_elsewhere(self) -> None:
        shop = Shop([job("a", "Clear", 600, 2)], coating(minutes=[480.0, 0.0, 480.0]))
        self.assertAlmostEqual(shop.run(shop.by_date())["a"][1], 2.25)  # the day off is jumped over
        two = Shop([job("a", "Clear", 300, 0), job("b", "Clear", 300, 0)], coating(units=2))
        self.assertEqual({t[3] for t in two.run(two.by_date()).values()}, {0, 1})
        out = Shop([Job("x", "x", wait=5, due=5)], {})
        self.assertEqual(out.run(out.best())["x"][:2], (0.0, 5.0))
        with self.assertRaises(NoTime):
            Shop([job("a", "Clear", 1, 0)], coating(minutes=[0.0]))

    def test_an_order_in_which_jobs_wait_for_each_other_is_refused(self) -> None:
        shop = Shop([job("a", "Clear", 10, 0), job("b", "Clear", 10, 0, after=("a",))], coating())
        self.assertIsNone(shop.judge({"c": ["b", "a"]}))
        self.assertEqual(shop.best(), {"c": ["a", "b"]})

    def test_rejects(self) -> None:
        self.assertEqual((reject_rate(98, 2, 3), reject_rate(98, 2, 2), reject_rate(0, 9, 9)), (0.02, 0.0, 0.5))


class TestProduction(PlanningCase):
    """FG and SLOW run on one line, a minute each, 8 hours a day. SUB is made elsewhere in 2 days, and is in the store unless a test takes it."""

    def setUp(self) -> None:
        super().setUp()
        shift = self.svc.create_shift(*self.ctx, {"code": "D", "name": "Day", "start_time": "08:00", "end_time": "16:00", "break_minutes": 0, "working_days": "1,2,3,4,5,6,7"}, self.maker)["id"]
        self.line = self.svc.create_work_center(*self.ctx, {"code": "LINE", "name": "Line", "center_type": "machine", "labour_rate": 60, "shift_ids": [shift]}, self.maker)["id"]
        routing = self.svc.create_routing(*self.ctx, {"code": "R", "name": "R", "operations": [{"seq": 10, "name": "Run", "work_center_id": self.line, "setup_minutes": 30, "run_minutes": 1}]}, self.maker)["id"]
        self.app.db.execute("UPDATE mfg_boms SET routing_id = ? WHERE item_id IN (?, ?)", (routing, self.fg, self.slow))
        for item, family in ((self.fg, "Clear"), (self.slow, "Brown")):
            self.svc.set_family(*self.ctx, {"item_id": item, "family": family}, self.maker)
        for a, b in (("Clear", "Brown"), ("Brown", "Clear")):
            self.svc.set_changeover(*self.ctx, {"work_center_id": self.line, "from_family": a, "to_family": b, "minutes": 60}, self.maker)
        if "missing_material" not in self.id():
            self.fill(self.sub, 100000)

    def fill(self, item, qty):
        self.inv.record_stock_movement(*self.ctx, item, self.main, qty, unit_cost=1, movement_type="opening")

    def wants(self, item, qty, days, **more):
        due = (dt.date.today() + dt.timedelta(days=days)).isoformat()
        return self.sales.create_sales_order(*self.ctx, self.irregular, [{"item_id": item, "qty": qty, "unit_price": 10}], reserve_stock=False, deliver_by=due, **more)["order_no"]

    def test_orders_are_put_family_by_family_and_kept(self) -> None:
        numbers = [self.wants(self.slow if n % 2 else self.fg, 60, 1 + n) for n in range(6)]
        found = self.plan.production(*self.ctx)
        best, dates, _ = found["plans"]
        self.assertEqual((best["changeovers"], best["minutes"], best["late"]), (2, 90, 0))  # the first setup and one change
        self.assertEqual((dates["changeovers"], dates["minutes"]), (6, 330))
        runs = found["machines"][0]["runs"]
        self.assertEqual([(r["name"], r["qty"]) for r in runs], [("FG", 180), ("SLOW", 180)])
        self.assertEqual(runs[0]["for"], sorted(numbers[::2]))
        self.assertTrue(all(o["rest"] == 0 for o in found["orders"]))

    def test_an_order_that_is_too_large_is_split(self) -> None:
        # Two days until the end of tomorrow: 960 minutes, 30 of them setup. 930 of 1,500 are ready.
        self.wants(self.fg, 1500, 1)
        order = self.plan.production(*self.ctx)["orders"][0]
        self.assertEqual((order["in_time"], order["rest"], order["rest_value"], order["centre"], order["hours"], order["why"], order["leave"]), (930, 570, 5700, "Line", 9.5, "", []))
        self.assertEqual(order["ready"], (dt.date.today() + dt.timedelta(days=3)).isoformat())

    def test_missing_material_is_named_and_left_out_if_the_order_is(self) -> None:
        self.wants(self.fg, 200, 5)  # 200 x 3 x 2 is 1,200 of RAW, and 1,000 is in the store
        found = self.plan.production(*self.ctx)
        order = found["orders"][0]
        # 166 pieces can be made from what is there, so only 34 wait.
        self.assertEqual((order["in_time"], order["rest"], order["why"], [(m["name"], m["qty"]) for m in order["leave"]]), (166, 34, "RAW", [("RAW", 200)]))
        self.assertEqual(order["ready"], (dt.date.today() + dt.timedelta(days=32)).isoformat())  # 30 days for RAW and 2 for SUB, then under a day

    def test_a_batch_is_divided_only_when_that_helps(self) -> None:
        self.wants(self.fg, 200, 5)
        self.fill(self.raw, 200)  # now enough for all of it
        self.assertEqual([r["qty"] for r in self.plan.production(*self.ctx)["machines"][0]["runs"]], [200])

    def test_stock_and_open_work_orders_are_used_first(self) -> None:
        self.fill(self.fg, 40)
        self.wants(self.fg, 100, 3)
        soon = (dt.date.today() + dt.timedelta(days=2)).isoformat()
        wo = self.svc.create_work_order(*self.ctx, {"item_id": self.fg, "qty": 50, "due_date": soon}, self.maker)
        runs = self.plan.production(*self.ctx)["machines"][0]["runs"]
        self.assertEqual(sorted((r["number"], r["qty"]) for r in runs), [("", 10), (wo["wo_no"], 50)])

    def test_real_rejects_raise_what_is_started_and_bought(self) -> None:
        self.year()
        before = self.found()["SUB"]["per_month"]
        for _ in range(3):
            wo = self.svc.create_work_order(*self.ctx, {"item_id": self.fg, "qty": 10}, self.maker)
            self.app.db.execute("UPDATE mfg_work_orders SET status = 'closed', qty_received = 8, qty_rejected = 2 WHERE id = ?", (wo["id"],))
        self.assertEqual(self.plan.losses(*self.ctx)[self.fg]["rate"], 0.2)
        self.assertAlmostEqual(self.found()["SUB"]["per_month"], before / 0.8)
        self.wants(self.slow, 8, 1)
        self.wants(self.fg, 800, 20)
        runs = self.plan.production(*self.ctx)["machines"][0]["runs"]
        self.assertEqual([r["qty"] for r in runs if r["name"] == "SLOW"], [8])
        found = self.plan.production(*self.ctx)["waste"][0]
        self.assertEqual((found["name"], found["rejected"], found["start"]), ("FG", 6, 1250))

    def test_a_date_for_a_quote_comes_after_the_promises_already_made(self) -> None:
        day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()  # noqa: E731
        pack = self.app.services["po_automation"].settings(*self.ctx)["pack_days"]
        free = self.plan.promise(*self.ctx, self.slow, 400)
        self.assertEqual((free["ready"], free["from_stock"]), (day(0 + pack), 0))
        self.wants(self.fg, 1400, 2)  # fills the line until the end of the third day
        busy = self.plan.promise(*self.ctx, self.slow, 400, day(2))
        self.assertEqual((busy["ready"], busy["in_time"]), (day(3 + pack), False))
        self.assertIn("Line has 24 hours of other work first", busy["held_up"])
        self.fill(self.slow, 500)
        self.assertEqual(self.plan.promise(*self.ctx, self.slow, 400)["ready"], day(pack))
        self.assertEqual(self.plan.promise(*self.ctx, self.raw, 1100)["ready"], day(30 + pack))  # sold as it is bought: 1,000 in the store, the rest in 30 days
        self.assertEqual(self.plan.production(*self.ctx)["orders"][0]["rest"], 0)  # asking changes nothing

    def test_small_runs_for_stock_are_put_together(self) -> None:
        self.year(qty=30)  # 7 a week, a minute each, and a changeover of 30 minutes
        runs = self.plan.production(*self.ctx)["machines"][0]["runs"]
        self.assertEqual([r["name"] for r in runs], ["FG"])
        self.assertGreater(runs[0]["qty"], 28)

    def test_a_late_order_is_finished_before_stock_that_can_wait(self) -> None:
        self.year(qty=30)
        self.fill(self.fg, 100)  # weeks of sales: enough to sell from, less than the minimum and the coming weeks ask for
        order = self.wants(self.slow, 1500, 1)
        found = self.plan.production(*self.ctx)
        self.assertGreater(found["orders"][0]["rest"], 0)
        self.assertEqual([r["for"] for r in found["machines"][0]["runs"]][0], [order])
        self.assertEqual({r["first"] for r in found["machines"][0]["runs"]}, {""})

    def test_a_part_made_on_the_same_machine_as_its_product(self) -> None:
        part, top = self.item("PART"), self.item("TOP")
        self.bom(part, [{"item_id": self.raw, "qty": 1}])
        self.bom(top, [{"item_id": part, "qty": 1}])
        self.app.db.execute("UPDATE mfg_boms SET routing_id = (SELECT id FROM mfg_routings WHERE code = 'R') WHERE item_id IN (?, ?)", (part, top))
        for item, family in ((top, "A"), (part, "B")):
            self.svc.set_family(*self.ctx, {"item_id": item, "family": family}, self.maker)
        self.wants(top, 10, 5)
        found = self.plan.production(*self.ctx)
        self.assertEqual([r["name"] for r in found["machines"][0]["runs"]], ["PART", "TOP"])
        self.assertEqual([p["name"] for p in found["plans"]], ["Suggested", "In order of date"])  # one run of each family, A first, can't be done

    def test_nothing_to_make_and_a_machine_without_hours(self) -> None:
        self.assertEqual(self.plan.production(*self.ctx)["plans"], [])
        self.wants(self.fg, 5, 3)
        self.app.db.execute("DELETE FROM mfg_work_center_shifts")
        self.app.db.execute("UPDATE mfg_shifts SET working_days = ''")
        self.assertIn("no working hours", self.plan.production(*self.ctx)["problem"])


del PlanningCase

if __name__ == "__main__":
    unittest.main()
