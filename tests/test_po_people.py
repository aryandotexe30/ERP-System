"""Who is free and who does what for a customer's order. Every expected figure was worked out by hand."""
from __future__ import annotations

import unittest
from decimal import Decimal as D

from packages.modules.po_automation.workforce import Centre, Crew, Given, Person, Task
from tests.test_po_automation import Case, day

MON, TUE, WED = "2027-01-04", "2027-01-05", "2027-01-06"


class TestCrew(unittest.TestCase):
    """One 480-minute shift a day for everyone unless said."""

    def crew(self, listed, taken=0, given=(), need=1, pace="1", away=()):
        people = [Person(p, p.upper()) for p in sorted({p for who in listed.values() for p in who})]
        busy = taken if isinstance(taken, dict) else {wc: taken for wc in listed}
        centres = [Centre(wc, wc, need, D(pace), lambda d: D(480), lambda d, t=D(busy.get(wc, 0)): t if d < "2027-01-10" else D(0), tuple(who)) for wc, who in listed.items()]
        return Crew(MON, people, centres, lambda p, d: D(0) if (p, d) in away or d == "2027-01-10" else D(480), given)

    def names(self, out):
        return [(d, p, float(m)) for _, d, p, m in out["work"]]

    def test_named_work_and_the_share_of_other_work_come_off(self) -> None:
        # Monday to Saturday is 6 × 480 = 2,880 for each. 288 a day taken is 1,728 in the week, 240 of it has a's name on it.
        crew = self.crew({"slit": ["a", "b"]}, taken=288, given=[Given("a", "slit", MON, D(240), "WO-1")])
        # The other 1,488 is shared over what is left, 5,760 − 240 = 5,520.
        self.assertAlmostEqual(float(crew.free("a", MON)), 240 * (1 - 1488 / 5520), places=6)
        self.assertAlmostEqual(float(crew.free("b", MON)), 480 * (1 - 1488 / 5520), places=6)
        self.assertAlmostEqual(float(crew.free("a", MON) + crew.other("a", MON) + crew.named("a", MON)), 480, places=6)
        self.assertEqual(crew.free("a", "2027-01-03"), 0)  # yesterday is over

    def test_one_person_does_it_when_one_can(self) -> None:
        crew = self.crew({"slit": ["a", "b"]}, given=[Given("a", "x", MON, D(300), "WO-1")])
        out = crew.assign([Task("job", "slit", ((MON, D(200)), (TUE, D(100))))])
        self.assertEqual(self.names(out), [(MON, "b", 200.0), (TUE, "b", 100.0)])  # a has only 180 left, and b stays on it
        self.assertEqual(out["short"], [])

    def test_a_specialist_goes_before_someone_who_runs_two_machines(self) -> None:
        crew = self.crew({"coat": ["a"], "slit": ["a", "b"]})
        self.assertEqual(self.names(crew.assign([Task("s", "slit", ((MON, D(100)),))])), [(MON, "b", 100.0)])

    def test_someone_away_is_replaced(self) -> None:
        crew = self.crew({"slit": ["a", "b"]}, away=[("a", TUE)])
        out = crew.assign([Task("s", "slit", ((MON, D(480)), (TUE, D(480))))])
        self.assertEqual(self.names(out), [(MON, "a", 480.0), (TUE, "b", 480.0)])

    def test_two_people_at_one_machine_are_two_different_people(self) -> None:
        crew = self.crew({"press": ["a", "b"]}, need=2)
        out = crew.assign([Task("s", "press", ((MON, D(200)),))])
        self.assertEqual(self.names(out), [(MON, "a", 200.0), (MON, "b", 200.0)])
        alone = self.crew({"press": ["a", "b"]}, need=2, away=[("b", MON)])
        out = alone.assign([Task("s", "press", ((MON, D(200)),))])
        self.assertEqual((self.names(out), [(wc, d, float(m)) for _, wc, d, m in out["short"]]), ([(MON, "a", 200.0)], [("press", MON, 200.0)]))

    def test_pace(self) -> None:
        # At 80%, 384 planned minutes are a full shift.
        crew = self.crew({"slit": ["a"]}, pace="0.8")
        self.assertEqual(crew.minutes("slit", MON), 384)
        self.assertEqual(self.names(crew.assign([Task("s", "slit", ((MON, D(160)),))])), [(MON, "a", 200.0)])


class TestPeopleInOrders(Case):
    def setUp(self) -> None:
        super().setUp()
        self.hr = self.app.services["hrms"]
        self.shift = self.hr.save_shift(*self.k, {"name": "Every day", "start_time": "09:00", "end_time": "17:00", "break_minutes": 0, "weekly_offs": []}, self.boss["id"])["id"]
        self.asha, self.bina = (self.hr.create_employee(*self.k, {"full_name": n, "designation": "Fitter", "joined_on": "2020-01-01", "shift_id": self.shift}, self.boss["id"])["id"] for n in ("Asha", "Bina"))

    def leave(self, who, start, end, decide="approved"):
        kind = next(t["id"] for t in self.hr.list_leave_types(*self.k) if t["code"] == "LWP")
        asked = self.hr.request_leave(*self.k, who, {"leave_type_id": kind, "from_date": start, "to_date": end, "reason": "Private matter"}, self.boss["id"])
        return self.hr.decide_leave(*self.k, asked["id"], {"decision": decide}, self.boss["id"]) if decide else asked

    def list_both(self, *who):
        return self.svc.set_crew(*self.k, self.bench, {"employee_ids": list(who or (self.asha, self.bina))}, self.boss["id"])

    def steps(self, order):
        return [(w["for"], [(d["day"], next(x["name"] for x in w["who"] if x["id"] == d["person"]), d["minutes"]) for d in w["days"]]) for w in order["plan"]["people"]["work"]]

    def test_nobody_listed_plans_by_the_machine_and_says_so(self) -> None:
        order = self.add(("PUMP", "Pump", 10, "Nos", 5000))
        self.assertEqual(order["plan"]["people"]["nobody_listed"], ["Bench"])
        self.assertIn("people", self.asks(order, "info"))
        self.assertEqual(self.asks(order), set())
        self.assertEqual(order["plan"]["options"][0]["last"], day(7))

    def test_names_go_from_the_plan_to_the_job_cards_and_back(self) -> None:
        self.list_both()
        order = self.add(("PUMP", "Pump", 10, "Nos", 5000))
        # 7 casings take 70 minutes tomorrow, 7 pumps take 140 on day 6, when the motors are in.
        self.assertEqual(self.steps(order), [("Case", [(day(1), "Asha", 70.0)]), ("Pump", [(day(6), "Asha", 140.0)])])
        rows = {r["name"]: r for r in order["plan"]["people"]["rows"]}
        self.assertEqual((rows["Asha"]["shift"], rows["Asha"]["here"], rows["Asha"]["left"], rows["Bina"]["left"]), (960, 210, 750, 960))
        self.assertIn("Asha is free to do it.", order["plan"]["words"])
        done = self.go(order)
        cards = [c for x in done["track"]["links"] if x["kind"] == "work_order" for c in self.mfg.get_work_order(*self.k, x["id"])["job_cards"]]
        self.assertEqual([(c["operator_name"], c["status"]) for c in cards], [("Asha", "pending")] * 2)
        # The next order sees Asha's name on that work, and the board shows it too.
        board = {r["name"]: r for r in self.svc.people_board(*self.k)["board"]}
        self.assertEqual(board["Asha"]["days"][1]["named"], 70)
        self.svc.undo(*self.k, order["id"], "", self.boss)
        self.assertEqual(self.count("poa_work"), 0)

    def test_everyone_away_moves_the_date(self) -> None:
        self.list_both()
        for who in (self.asha, self.bina):
            self.leave(who, day(6), day(7))
        order = self.add(("PUMP", "Pump", 10, "Nos", 5000))
        self.assertEqual(order["plan"]["make"][1]["start"], day(8))
        self.assertEqual(order["plan"]["options"][0]["last"], day(9))
        self.assertIn("With more people on Bench, everything could go on", order["plan"]["more_people"])
        self.assertNotIn("Private", str(order))

    def test_leave_taken_after_the_plan_was_shown(self) -> None:
        self.list_both()
        order = self.add(("PUMP", "Pump", 10, "Nos", 5000))
        self.leave(self.asha, day(6), day(6), decide=None)
        self.assertIn("asked for leave", next(c["text"] for c in self.svc.refresh(*self.k, order["id"])["checks"] if c["key"] == "people"))
        self.leave(self.asha, day(1), day(1))
        with self.assertRaisesRegex(ValueError, "changed since this plan"):
            self.go(order)
        again = self.svc.get_order(*self.k, order["id"])
        self.assertEqual(self.steps(again)[0], ("Case", [(day(1), "Bina", 70.0)]))

    def test_away_after_it_was_set_up_and_handed_over(self) -> None:
        self.list_both()
        order = self.go(self.add(("PUMP", "Pump", 10, "Nos", 5000)))
        self.assertEqual([w["warn"] for w in order["track"]["people"]], ["", ""])
        self.leave(self.asha, day(6), day(6))
        work = self.svc.get_order(*self.k, order["id"])["track"]["people"]
        self.assertEqual([bool(w["warn"]) for w in work], [False, True])
        late = next(w for w in work if w["warn"])
        ask = {"job_card_id": late["job_card_id"], "employee_id": self.asha}
        self.assertEqual([(p["name"], p["can"]) for p in self.svc.stand_ins(*self.k, order["id"], *ask.values())], [("Bina", 140.0)])
        with self.assertRaisesRegex(ValueError, "Choose someone"):
            self.svc.hand_over(*self.k, order["id"], {**ask, "to": "nobody"}, self.boss["id"])
        self.svc.hand_over(*self.k, order["id"], {**ask, "to": self.bina}, self.boss["id"])
        self.assertEqual([(w["name"], w["warn"]) for w in self.svc.get_order(*self.k, order["id"])["track"]["people"]], [("Asha", ""), ("Bina", "")])
        self.assertEqual(self.app.db.fetchone("SELECT operator_name FROM mfg_job_cards WHERE id = ?", (late["job_card_id"],))["operator_name"], "Bina")

    def test_one_person_is_never_in_two_places(self) -> None:
        # A second bench makes the casings. Asha alone runs both, so what both machines could do side by side takes her two days.
        who = self.boss["id"]
        other = self.mfg.create_work_center(*self.k, {"code": "CUT", "name": "Cutter", "shift_ids": [s["id"] for s in self.mfg.list_shifts(*self.k)]}, who)["id"]
        plate = self.item("PLATE", 0, 900, 0)
        route = self.mfg.create_routing(*self.k, {"code": "RC", "name": "r", "operations": [{"seq": 10, "name": "Cut", "work_center_id": other, "run_minutes": 48}]}, who)["id"]
        self.mfg.activate_bom(*self.k, self.mfg.create_bom(*self.k, {"item_id": plate, "routing_id": route, "lines": [{"item_id": self.steel, "qty": 1}]}, who)["id"], who)
        case = self.item("BOX", 0, 700, 0)
        route = self.mfg.create_routing(*self.k, {"code": "RB", "name": "r", "operations": [{"seq": 10, "name": "Fold", "work_center_id": self.bench, "run_minutes": 48}]}, who)["id"]
        self.mfg.activate_bom(*self.k, self.mfg.create_bom(*self.k, {"item_id": case, "routing_id": route, "lines": [{"item_id": self.steel, "qty": 1}]}, who)["id"], who)
        for centre in (self.bench, other):
            self.svc.set_crew(*self.k, centre, {"employee_ids": [self.asha]}, who)
        order = self.add(("PLATE", "Plate", 10, "Nos", 900), ("BOX", "Box", 10, "Nos", 700))
        days = {}
        for _, rows in self.steps(order):
            for d, _, minutes in rows:
                days[d] = days.get(d, 0) + minutes
        self.assertEqual(order["plan"]["people"]["short"], [])
        self.assertLessEqual(max(days.values()), 480.5)
        self.assertEqual(round(sum(days.values())), 960)
        self.assertEqual(order["plan"]["options"][0]["last"], day(3))  # with a second person it would be day 2

    def test_who_may_change_the_list(self) -> None:
        with self.assertRaisesRegex(ValueError, "choose at least 3"):
            self.svc.set_crew(*self.k, self.bench, {"employee_ids": [self.asha, self.bina], "people": 3}, self.boss["id"])
        with self.assertRaises(KeyError):
            self.svc.set_crew(*self.k, self.bench, {"employee_ids": ["x"]}, self.boss["id"])
        # Someone who leaves drops out of every plan from that day.
        self.list_both(self.asha)
        self.hr.start_exit(*self.k, self.asha, {"exit_date": day(3), "exit_reason": "Moving away"}, self.boss["id"])
        order = self.add(("PUMP", "Pump", 10, "Nos", 5000))
        self.assertFalse(order["plan"]["possible"])
        self.assertIn("who can run it", order["plan"]["reason"])


if __name__ == "__main__":
    unittest.main()
