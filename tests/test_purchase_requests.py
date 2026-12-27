from __future__ import annotations

import datetime as dt
import json
import unittest

from apps.api.app import ERPApplication
from packages.core.config import AppConfig

P = "/api/v1/procurement"


class TestPurchaseRequests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.k = (self.tid, self.cid)
        s = self.app.services
        self.inv, self.proc, self.dms = s["inventory"], s["procurement"], s["dms"]
        self.owner, self.store, self.buyer, self.auditor = (self.person(n, r) for n, r in (("owner", "Admin"), ("store", "WarehouseManager"), ("buyer", "ProcurementManager"), ("auditor", "Auditor")))
        self.rod = self.inv.create_item(*self.k, "ROD", "Steel Rod", standard_cost=100, tax_rate=18)["id"]
        self.bolt = self.inv.create_item(*self.k, "BOLT", "Bolt", standard_cost=5, tax_rate=18)["id"]
        self.vendor, self.other = (self.proc.create_vendor(*self.k, c, n)["id"] for c, n in (("V1", "Vendor One"), ("V2", "Vendor Two")))

    def tearDown(self) -> None:
        self.app.db.close()

    def person(self, name, role):
        return self.app.auth.create_user(self.tid, f"{name}@x.in", name.title(), "Password1", [role])["id"]

    def call(self, who, method, path, body=None, expect=200):
        headers = {"Authorization": f"Bearer {self.app.auth.issue_jwt(self.app.auth.get_user(self.tid, who))}"}
        status, _, raw = self.app.handle_api(method, path, {}, headers, body, "1.1.1.1")
        self.assertEqual(status, expect, raw)
        return json.loads(raw)

    def ask(self, who=None, items=None, expect=200, **more):
        return self.call(who or self.store, "POST", f"{P}/requisitions", {"items": items or [{"item_id": self.rod, "qty": 10}, {"item_id": self.bolt, "qty": 100}], **more}, expect)

    def decide(self, req, decision="approved", who=None, expect=200, **more):
        return self.call(who or self.owner, "POST", f"{P}/requisitions/{req['id']}/decide", {"decision": decision, **more}, expect)

    def order(self, req, lines, expect=200, **more):
        lines = [{"item_id": i, "description": "x", "qty": q, "unit_cost": c, "tax_rate": 18} for i, q, c in lines]
        return self.call(self.buyer, "POST", f"{P}/purchase-orders", {"vendor_id": self.vendor, "requisition_id": req["id"], "lines": lines, **more}, expect)

    def state(self, req):
        return self.proc.purchase_request(*self.k, req["id"])

    def test_ask_approve_and_order_in_parts(self) -> None:
        soon = (dt.date.today() + dt.timedelta(days=5)).isoformat()
        req = self.ask(note="Running low", needed_by=soon, department="Stores")
        self.assertEqual((req["status"], req["asked_by"], req["needed_by"], req["estimate"]), ("open", "Store", soon, 1500.0))
        self.order(req, [(self.rod, 10, 100)], expect=400)  # not approved yet
        self.decide(req, who=self.buyer, expect=403)
        self.assertEqual(self.decide(req)["decided_by_name"], "Owner")
        self.decide(req, expect=400)

        first = self.order(req, [(self.rod, 10, 100), (self.bolt, 40, 5)])
        now = self.state(req)
        self.assertEqual((now["status"], [i["left"] for i in now["items"]], now["orders"][0]["po_no"]), ("approved", [0.0, 60.0], first["po_no"]))
        self.order(req, [(self.bolt, 60, 5)])
        self.assertEqual(self.state(req)["status"], "converted")
        self.order(req, [(self.bolt, 1, 5)], expect=400)

        self.call(self.buyer, "POST", f"{P}/purchase-orders/{first['id']}/cancel", {"reason": "Late"})
        now = self.state(req)
        self.assertEqual((now["status"], [i["left"] for i in now["items"]]), ("approved", [10.0, 40.0]))
        self.assertEqual(self.call(self.buyer, "POST", f"{P}/requisitions/{req['id']}/finish", {})["status"], "converted")

    def test_the_order_limit_still_applies(self) -> None:
        req = self.ask(items=[{"item_id": self.rod, "qty": 1000}])
        self.decide(req)
        po = self.order(req, [(self.rod, 1000, 100)])
        self.assertEqual((po["status"], self.state(req)["status"]), ("pending_approval", "converted"))
        self.app.approvals.decide(self.tid, po["approval_request_id"], self.owner, "rejected", "Too much")
        self.assertEqual(self.state(req)["status"], "approved")

    def test_approving_from_the_approvals_screen(self) -> None:
        req = self.ask()
        waiting = self.app.approvals.list_pending(self.tid)
        self.assertEqual([(a["entity_id"], a["summary"]) for a in waiting], [(req["id"], f"{req['req_no']}: 10 PCS Steel Rod and 1 more")])
        self.call(self.owner, "POST", f"/api/v1/core/approvals/{waiting[0]['id']}/decide", {"decision": "rejected", "comment": "Use the old stock"})
        now = self.state(req)
        self.assertEqual((now["status"], now["decision_note"], now["decided_by_name"]), ("rejected", "Use the old stock", "Owner"))

    def test_reject_needs_a_reason_and_withdraw_is_for_the_asker(self) -> None:
        req = self.ask()
        self.decide(req, "rejected", expect=400)
        self.decide(req, "maybe", expect=400)
        self.call(self.buyer, "POST", f"{P}/requisitions/{req['id']}/withdraw", {}, 403)
        self.assertEqual(self.call(self.store, "POST", f"{P}/requisitions/{req['id']}/withdraw", {})["status"], "rejected")
        self.assertEqual(self.app.approvals.list_pending(self.tid), [])
        self.decide(req, expect=400)

    def test_who_may_ask_and_what_is_checked(self) -> None:
        self.ask(self.auditor, expect=403)
        self.assertEqual(self.ask(self.owner)["status"], "approved")
        merged = self.ask(items=[{"item_id": self.rod, "qty": 2}, {"item_id": self.rod, "qty": 3}])
        self.assertEqual([i["qty"] for i in merged["items"]], [5.0])
        for items in ([{"item_id": self.rod, "qty": 0}], [{"item_id": self.rod, "qty": "many"}], [{"item_id": self.rod, "qty": "NaN"}], ["x"]):
            self.ask(items=items, expect=400)
        self.ask(items=[{"item_id": "nope", "qty": 1}], expect=404)
        self.ask(needed_by="2020-01-01", expect=400)

    def test_another_company_cannot_use_a_request(self) -> None:
        req = self.ask()
        elsewhere = self.app.tenancy.create_company(self.tid, "OTH", "Other Works")["id"]
        self.assertEqual(self.proc.purchase_requests(self.tid, elsewhere), [])
        for act in (lambda: self.proc.decide_requisition(self.tid, elsewhere, req["id"], self.owner, "approved"), lambda: self.proc.approved_requisition(self.tid, elsewhere, req["id"])):
            self.assertRaises(KeyError, act)

    def test_planner_requests_are_approved_the_same_way(self) -> None:
        req = self.proc.create_requisition(*self.k, [{"item_id": self.rod, "qty": 4}], self.buyer, "Production", "mrp")
        self.assertEqual(self.decide(req)["status"], "approved")

    def test_prices_then_order_keep_the_link(self) -> None:
        req = self.ask()
        who = self.dms.actor(self.app.auth.get_user(self.tid, self.owner))
        asked = {"title": "Rods", "vendor_ids": [self.vendor, self.other], "items": [{"item_id": self.rod, "qty": 10}], "requisition_id": req["id"]}
        self.assertRaises(ValueError, self.dms.create_price_request, *self.k, who, asked)
        self.decide(req)
        rfq = self.dms.create_price_request(*self.k, who, asked)
        self.assertEqual(self.state(req)["price_requests"], [{"id": rfq["id"], "rfq_no": rfq["rfq_no"], "status": "open"}])
        self.proc.submit_rfq_quote(self.tid, rfq["id"], self.vendor, 950)
        link = {"rfq_id": rfq["id"]}
        self.order(req, [(self.rod, 10, 95)], expect=400, **link)  # nobody chosen yet
        self.dms.decide_price_request(*self.k, who, rfq["id"], {"decision": "awarded", "vendor_id": self.vendor})
        self.order(req, [(self.rod, 10, 95)], expect=400, vendor_id=self.other, **link)
        po = self.order(req, [(self.rod, 10, 95)], **link)
        self.order(req, [(self.rod, 10, 95)], expect=400, **link)
        shown = self.dms.list_price_requests(*self.k)["requests"][0]
        self.assertEqual((shown["order"]["po_no"], shown["requisition"]["req_no"], shown["lines"]), (po["po_no"], req["req_no"], [{"item_id": self.rod, "qty": 10.0}]))


if __name__ == "__main__":
    unittest.main()
