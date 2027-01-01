"""Planning in the background, and the one notice when it is over."""
from __future__ import annotations

import datetime as dt
import os
import tempfile
import threading
import time
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from tests.test_po_automation import Case


class TestBackground(Case):
    def held(self, *rows, **kw):
        """Take an order in, but keep its background work from starting."""
        jobs = []
        self.svc._run = lambda job, *args: jobs.append((job, args))
        try:
            return self.add(*rows, **kw), jobs
        finally:
            del self.svc._run

    def notices(self, who):
        return [n for n in self.app.services["dms"].inbox(*self.k, self.app.services["dms"].actor(who))["notifications"] if n["event"] == "customer_po"]

    def test_it_is_there_at_once_and_planned_after(self) -> None:
        order, jobs = self.held(("PUMP", "", 5, "Nos", 5000))
        self.assertEqual((order["status"], order["plan"], [w["found"] for w in order["work"]][0]), ("planning", {}, ""))
        self.assertEqual(self.notices(self.boss), [])
        with self.assertRaises(ValueError):
            self.svc.go_ahead(*self.k, order["id"], "", self.boss)
        [(job, args)] = jobs
        job(*args)
        now = self.svc.get_order(*self.k, order["id"])
        self.assertEqual((now["status"], now["plan"]["possible"], now["work"]), ("review", True, []))
        self.assertEqual(self.count("sales_orders"), 1)  # nothing is set up without the approval
        job(*args)  # a second run finds nothing to do
        self.assertEqual(len([e for e in self.svc.get_order(*self.k, order["id"])["events"] if e["what"] == "Worked out the plan"]), 1)

    def test_only_someone_who_can_approve_is_told_it_waits(self) -> None:
        self.add(("PUMP", "", 5, "Nos", 5000))  # needs production and a purchase
        self.assertEqual([n["subject"] for n in self.notices(self.boss)], ["PO A-100 from Example Agro Traders is planned and waits for your approval"])
        self.assertEqual(self.notices(self.seller), [])
        self.add(("VALVE", "", 2, "Nos", 500), number="A-101")  # only stock
        self.assertEqual(len(self.notices(self.seller)), 1)

    def test_a_question_and_an_order_that_ran_alone_say_so(self) -> None:
        self.add(("NOSUCH", "Thing", 5, "Nos", 5000))
        self.assertIn("needs you", self.notices(self.seller)[0]["subject"])
        self.svc.save_settings(*self.k, {"automatic": True, "max_value": 100000}, self.boss["id"])
        self.assertEqual(self.add(("VALVE", "", 2, "Nos", 500), number="A-102")["status"], "done")
        self.assertIn("PO A-102 from Example Agro Traders was set up by itself", [n["subject"] for n in self.notices(self.boss)])

    def test_cut_short_by_a_restart(self) -> None:
        order, _ = self.held(("VALVE", "", 2, "Nos", 500))
        self.svc.list_orders(*self.k)
        self.assertEqual(self.svc.get_order(*self.k, order["id"])["status"], "planning")  # still young
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=3)).replace(microsecond=0).isoformat()
        self.app.db.execute("UPDATE poa_orders SET started_at = ?", (old,))
        self.svc.list_orders(*self.k)
        self.assertEqual(self.svc.get_order(*self.k, order["id"])["status"], "review")

    def test_a_fault_leaves_the_order_for_a_person(self) -> None:
        self.svc.look, right = (lambda *a, **k: 1 / 0), self.svc.look
        with self.assertLogs("packages.modules.po_automation", "ERROR"):
            order = self.add(("VALVE", "", 2, "Nos", 500))
        self.svc.look = right
        self.assertEqual((order["status"], order["problem"]), ("review", "The plan could not be made. Open the order to try again"))
        self.assertTrue(self.svc.refresh(*self.k, order["id"])["plan"]["possible"])


class TestThread(unittest.TestCase):
    def test_many_orders_at_once_on_a_real_file(self) -> None:
        """Planned in real threads while the screen keeps asking."""
        with tempfile.TemporaryDirectory() as place:
            app = ERPApplication(AppConfig.from_env(db_path=os.path.join(place, "a.db")))
            case = Case()
            try:
                tid = app.tenancy.ensure_default_tenant()["id"]
                cid = app.tenancy.ensure_default_company(tid)["id"]
                svc, inv, sales = (app.services[n] for n in ("po_automation", "inventory", "sales"))
                self.assertTrue(svc.background)
                boss = app.auth.get_user(tid, app.auth.create_user(tid, "boss@x.in", "Boss", "Password1", ["Admin"])["id"])
                main = inv.ensure_default_warehouses(tid, cid)["MAIN"]["id"]
                item = inv.create_item(tid, cid, "VALVE", "Valve", standard_cost=300, selling_price=500, can_be_sold=True)["id"]
                inv.record_stock_movement(tid, cid, item, main, 100, unit_cost=300, movement_type="opening")
                sales.create_customer(tid, cid, "C1", "Example Agro Traders")
                wrong = []

                def one(n):
                    try:
                        svc.take_in(tid, cid, {"text": case.text(("VALVE", "", 2, "Nos", 500), number=f"A-{n}")}, boss)
                    except Exception as exc:
                        wrong.append(exc)
                threads = [threading.Thread(target=one, args=(n,)) for n in range(6)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                self.assertEqual(wrong, [])
                until = time.time() + 30
                while time.time() < until:
                    orders = svc.list_orders(tid, cid)["orders"]
                    if all(o["status"] == "review" for o in orders):
                        break
                    time.sleep(0.05)
                self.assertEqual([(o["status"], o["possible"]) for o in orders], [("review", True)] * 6)
                time.sleep(0.3)  # the notices follow the last save
            finally:
                app.db.close()
