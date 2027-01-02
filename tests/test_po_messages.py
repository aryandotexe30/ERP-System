"""What each team, supplier and customer is told once an order is approved. No test here sends anything."""
from __future__ import annotations

import contextlib
import json

from tests.test_po_automation import Case, day


class FakeSmtp(contextlib.AbstractContextManager):
    """Stands in for a mail server and keeps what it is handed."""

    def __init__(self) -> None:
        self.sent, self.refuse = [], False

    def __call__(self, account, password):
        self.signed_in = (account["address"], password)
        return self

    def send_message(self, mail) -> None:
        if self.refuse:
            raise OSError("no route")
        self.sent.append((mail["To"], mail["Subject"], mail.get_content()))

    def quit(self) -> None:
        pass

    def __exit__(self, *exc) -> None:
        pass


class TestMessages(Case):
    def setUp(self) -> None:
        super().setUp()
        self.dms = self.app.services["dms"]
        self.dms.send_in_background = False
        self.smtp = self.dms.connect_smtp = FakeSmtp()
        make = lambda mail, name, role, team="General": self.app.auth.get_user(self.tid, self.app.auth.create_user(self.tid, mail, name, "Password1", [role], department=team)["id"])
        self.buyer, self.store = make("buyer@x.in", "Buyer", "ProcurementManager"), make("store@x.in", "Store", "WarehouseManager", "Stores")
        self.app.db.execute("UPDATE proc_vendors SET email = 'motor@house.in', phone = '9800000000'")
        self.app.db.execute("UPDATE sales_customers SET email = 'agro@traders.in'")

    def connect(self):
        self.dms.save_mail_account(*self.k, self.dms.actor(self.boss), {"provider": "other", "address": "erp@works.in", "from_name": "Works", "smtp_host": "mail.works.in", "password": "secret"})

    def inbox(self, who):
        return [n for n in self.dms.inbox(*self.k, self.dms.actor(who))["notifications"] if n["event"] == "team_message"]

    def by_team(self, order):
        return {m["team"]: m for m in order["messages"]}

    def test_each_hears_only_their_part_and_drafts_go_nowhere(self) -> None:
        order = self.add(("PUMP", "", 10, "Nos", 5000))
        drafts = self.by_team(order)
        self.assertEqual(set(drafts), {"production", "stores", "purchase", "accounts", "sales", "supplier", "customer"})
        self.assertEqual({m["state"] for m in order["messages"]}, {"draft"})
        self.assertEqual((self.count("poa_messages"), self.count("dms_outbox"), self.inbox(self.store)), (0, 0, []))
        done = self.by_team(self.go(order))
        self.assertEqual(done["stores"]["to_name"], "Store")     # by department
        self.assertEqual(done["purchase"]["to_name"], "Buyer")  # by role
        self.assertEqual(done["sales"]["to_name"], "Seller")
        [notice] = self.inbox(self.store)
        self.assertIn("MOTOR".title(), notice["body"])
        self.assertNotIn("₹", notice["body"])
        self.assertIn("₹", done["accounts"]["body"])
        po = self.app.db.fetchone("SELECT po_no FROM proc_purchase_orders")["po_no"]
        self.assertIn(po, done["supplier"]["subject"])
        self.assertNotIn("Agro", done["supplier"]["body"] + done["supplier"]["subject"])  # a supplier is not told who buys
        self.assertEqual(self.inbox(self.boss), [])  # approved it, and has just read it
        self.assertEqual({m["state"] for m in done.values()}, {"ready"})
        self.assertEqual(self.count("dms_outbox"), 0)

    def test_with_an_account_staff_get_theirs_and_outsiders_wait_for_a_press(self) -> None:
        self.connect()
        order = self.go(self.add(("PUMP", "", 10, "Nos", 5000)))
        now = self.by_team(order)
        self.assertEqual((now["stores"]["state"], now["supplier"]["state"], now["customer"]["state"]), ("going", "ready", "ready"))
        self.dms.tick()
        self.assertNotIn("agro@traders.in", [to for to, _, _ in self.smtp.sent])
        self.assertEqual(self.by_team(self.svc.get_order(*self.k, order["id"]))["stores"]["state"], "sent")
        with self.assertRaises(PermissionError):
            self.svc.send_message(*self.k, order["id"], now["supplier"]["id"], {}, self.seller)
        with self.assertRaises(ValueError):
            self.svc.send_message(*self.k, order["id"], now["customer"]["id"], {"emails": "not an address"}, self.seller)
        before = len(self.smtp.sent)
        sent = self.svc.send_message(*self.k, order["id"], now["customer"]["id"], {"body": "Thank you. It comes soon."}, self.seller)
        self.assertEqual(self.by_team(sent)["customer"]["state"], "going")
        with self.assertRaises(ValueError):  # a second press
            self.svc.send_message(*self.k, order["id"], now["customer"]["id"], {}, self.seller)
        self.dms.tick()
        self.dms.tick()
        self.assertEqual(self.smtp.sent[before:], [("agro@traders.in", "Your order A-100", "Thank you. It comes soon.\n")])

    def test_a_supplier_hears_nothing_before_the_purchase_is_approved(self) -> None:
        self.connect()
        self.svc.save_team(*self.k, "supplier", {"is_on": True, "by_itself": True}, self.boss["id"])
        self.inv.record_stock_movement(*self.k, self.steel, self.main, 10000, unit_cost=50, movement_type="opening")
        self.app.db.execute("UPDATE sales_customers SET credit_limit = 0")
        planner = self.app.auth.get_user(self.tid, self.app.auth.create_user(self.tid, "plan@x.in", "Planner", "Password1", ["SalesManager", "ManufacturingManager", "ProcurementManager"])["id"])
        order = self.go(self.add(("PUMP", "", 80, "Nos", 5000)), planner)  # 76 motors at 2,000 is over the limit, and this person may not approve it
        held = self.by_team(order)["supplier"]
        self.assertEqual(held["state"], "held")
        with self.assertRaisesRegex(ValueError, "not approved yet"):
            self.svc.send_message(*self.k, order["id"], held["id"], {}, self.boss)
        request = self.app.db.fetchone("SELECT id FROM core_approval_requests WHERE status = 'pending'")
        other = self.app.auth.create_user(self.tid, "two@x.in", "Two", "Password1", ["Admin"])["id"]
        self.app.services["approvals"].decide(self.tid, request["id"], other, "approved")
        self.assertEqual(self.by_team(self.svc.get_order(*self.k, order["id"]))["supplier"]["state"], "going")
        self.dms.tick()
        self.assertEqual(len([1 for to, _, _ in self.smtp.sent if to == "motor@house.in"]), 1)

    def test_undo_withdraws_what_has_not_left_and_tells_the_rest(self) -> None:
        self.connect()
        order = self.go(self.add(("PUMP", "", 10, "Nos", 5000)))
        supplier = self.by_team(order)["supplier"]
        self.svc.send_message(*self.k, order["id"], supplier["id"], {}, self.boss)
        self.dms.tick()
        gone = len(self.smtp.sent)
        undone = self.svc.undo(*self.k, order["id"], "", self.boss)
        late = {m["team"]: m for m in undone["messages"] if m["batch"] == "undo"}
        self.assertEqual(late["supplier"]["state"], "ready")   # a person decides when outsiders hear it
        self.assertNotIn("customer", late)                     # was never told
        self.assertEqual({m["team"]: m["state"] for m in undone["messages"] if m["batch"] == "plan"}["customer"], "withdrawn")
        self.dms.tick()
        self.assertTrue(all(s.startswith("Cancelled") for _, s, _ in self.smtp.sent[gone:]))
        self.assertEqual(sorted(to for to, _, _ in self.smtp.sent[gone:]).count("store@x.in"), 1)
        self.assertIn("Cancelled: PO A-100", [n["subject"] for n in self.inbox(self.store)])

    def test_undo_before_anything_left(self) -> None:
        self.connect()
        order = self.go(self.add(("PUMP", "", 10, "Nos", 5000)))
        self.svc.undo(*self.k, order["id"], "", self.boss)
        self.dms.tick()
        self.assertEqual(self.smtp.sent, [])  # the Inbox says it, so no email has to

    def test_a_failure_halfway_tells_nobody(self) -> None:
        self.connect()
        order = self.add(("PUMP", "", 10, "Nos", 5000))
        self.svc._log = lambda *a, **k: 1 / 0
        with self.assertRaises(ZeroDivisionError):
            self.go(order)
        del self.svc._log
        self.assertEqual((self.count("poa_messages"), self.count("dms_outbox"), self.inbox(self.store)), (0, 0, []))

    def test_a_mail_server_that_fails(self) -> None:
        self.connect()
        order = self.go(self.add(("VALVE", "", 2, "Nos", 500)))
        self.smtp.refuse = True
        for _ in range(4):
            self.dms.tick()
        stores = self.by_team(self.svc.get_order(*self.k, order["id"]))["stores"]
        self.assertEqual(stores["state"], "failed")
        self.smtp.refuse = False
        self.svc.send_message(*self.k, order["id"], stores["id"], {}, self.boss)
        self.dms.tick()
        self.assertEqual([to for to, _, _ in self.smtp.sent], ["store@x.in"])

    def test_choosing_people_and_switching_a_team_off(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.save_team(*self.k, "stores", {"is_on": True, "emails": "nonsense"}, self.boss["id"])
        self.svc.save_team(*self.k, "stores", {"is_on": True, "user_ids": [self.boss["id"]], "emails": "gate@works.in"}, self.boss["id"])
        self.svc.save_team(*self.k, "accounts", {"is_on": False}, self.boss["id"])
        now = self.by_team(self.go(self.add(("VALVE", "", 2, "Nos", 500))))
        self.assertEqual((now["stores"]["to_name"], now["stores"]["emails"]), ("Boss", ["gate@works.in", "boss@x.in"]))
        self.assertNotIn("accounts", now)
        self.assertEqual(len(self.inbox(self.boss)), 1)  # picked by name, so told

    def test_told_another_way(self) -> None:
        order = self.go(self.add(("VALVE", "", 2, "Nos", 500)))
        customer = self.by_team(order)["customer"]
        with self.assertRaisesRegex(ValueError, "No email account"):
            self.svc.send_message(*self.k, order["id"], customer["id"], {}, self.boss)
        self.assertEqual(self.by_team(self.svc.sent_by_hand(*self.k, order["id"], customer["id"], self.boss))["customer"]["state"], "by_hand")
        undone = self.svc.undo(*self.k, order["id"], "", self.boss)
        self.assertEqual([m["state"] for m in undone["messages"] if (m["batch"], m["team"]) == ("undo", "customer")], ["ready"])

    def test_made_up_addresses_are_never_written_to(self) -> None:
        self.connect()
        self.app.db.execute("UPDATE sales_customers SET email = 'agro@customer.example'")
        order = self.go(self.add(("VALVE", "", 2, "Nos", 500)))
        with self.assertRaisesRegex(ValueError, "real email address"):
            self.svc.send_message(*self.k, order["id"], self.by_team(order)["customer"]["id"], {}, self.boss)
        self.assertFalse([r for r in self.app.db.fetchall("SELECT recipient FROM dms_outbox") if "example" in r["recipient"]])
        self.assertEqual(json.loads(self.app.db.fetchone("SELECT emails_json FROM poa_messages WHERE team = 'customer'")["emails_json"]), ["agro@customer.example"])

    def test_a_supplier_found_later_gets_a_message_too(self) -> None:
        self.app.db.execute("UPDATE mfg_item_params SET vendor_id = ''")
        order = self.go(self.add(("PUMP", "", 10, "Nos", 5000), extra=f"Delivery date: {day(60)}"))
        self.assertNotIn("supplier", self.by_team(order))
        ask = next(x for x in order["track"]["links"] if x["kind"] == "requisition")
        later = self.svc.order_requested(*self.k, order["id"], {"requisition_id": ask["id"], "vendor_id": self.vendor, "costs": {self.motor: 2000}}, self.boss["id"])
        self.assertEqual(self.by_team(later)["supplier"]["to_name"], "Motor House")
