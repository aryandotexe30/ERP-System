from __future__ import annotations

import base64
import datetime as dt
import io
import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.dms_portals import channels
from packages.modules.dms_portals.notifications import fill, rupees

PASSWORD = "Correct-Horse-9"


def upload(name="note.txt", content=b"hello world", **more):
    return {"filename": name, "content_base64": base64.b64encode(content).decode("ascii"), **more}


class DmsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:", storage_dir=os.path.join(self.tmp.name, "files")))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.ctx = (self.tid, self.cid)
        s = self.app.services
        self.svc, self.inv, self.fin, self.proc, self.sales = (s[k] for k in ("dms", "inventory", "finance", "procurement", "sales"))
        self.owner = self.person("owner@x.in", "Asha Rao", "Admin")
        self.main = self.inv.ensure_default_warehouses(*self.ctx)["MAIN"]["id"]
        self.item = self.inv.create_item(*self.ctx, "ROD", "Steel Rod", standard_cost=10, selling_price=20)["id"]
        self.inv.record_stock_movement(*self.ctx, self.item, self.main, 500, unit_cost=10)

    def tearDown(self) -> None:
        self.app.db.close()
        self.tmp.cleanup()

    def person(self, email, name, *roles):
        return self.svc.actor(self.app.auth.create_user(self.tid, email, name, "Password1", list(roles)))

    def call(self, method, path, body=None, token="", scheme="Bearer", ip="1.1.1.1", **headers):
        path, _, search = path.partition("?")
        query = dict(p.split("=", 1) for p in search.split("&") if p)
        if token:
            headers["Authorization"] = f"{scheme} {token}"
        status, _, raw = self.app.handle_api(method, path, query, headers, body, ip)
        return status, json.loads(raw)

    def staff_token(self, who):
        return self.app.auth.issue_jwt(self.app.auth.get_user(self.tid, who.id))

    def folder(self, name="Drawings and specifications"):
        return next(f["id"] for f in self.svc.list_folders(*self.ctx, self.owner) if f["name"] == name)

    def add(self, who=None, **more):
        data = upload(**{k: more.pop(k) for k in ("name", "content") if k in more})
        return self.svc.add_document(*self.ctx, who or self.owner, {**data, **({} if "entity_type" in more else {"folder_id": self.folder()}), **more})


class DocumentTests(DmsCase):
    def test_versions_keep_every_file(self) -> None:
        doc = self.add(content=b"first", title="Drawing")
        self.svc.add_version(*self.ctx, self.owner, doc["id"], upload(content=b"second", note="Bigger hole"))
        with self.assertRaisesRegex(ValueError, "same file"):
            self.svc.add_version(*self.ctx, self.owner, doc["id"], upload(content=b"second"))
        read = lambda v=None: base64.b64decode(self.svc.read_file(*self.ctx, self.owner, doc["id"], v)["content_base64"])  # noqa: E731
        self.assertEqual([read(), read(1), read("2")], [b"second", b"first", b"second"])
        self.assertEqual([v["version"] for v in self.svc.get_document(*self.ctx, self.owner, doc["id"])["versions"]], [2, 1])

    def test_search_reads_inside_files(self) -> None:
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as z:
            z.writestr("word/document.xml", "<w:t>Impeller clearance</w:t><w:t>&amp; torque</w:t>")
        self.add(name="spec.docx", content=box.getvalue(), title="Pump spec", tags="Pump, urgent")
        self.add(name="b.txt", content=b"100% cotton", title="Cloth")
        find = lambda q, **kw: [d["title"] for d in self.svc.list_documents(*self.ctx, self.owner, query=q, **kw)]  # noqa: E731
        self.assertEqual(find("TORQUE impeller"), ["Pump spec"])
        self.assertEqual(find("100%"), ["Cloth"])
        self.assertEqual(find("_"), [])
        self.assertEqual(find("", tag="urgent"), ["Pump spec"])
        self.assertIn("Impeller", self.svc.list_documents(*self.ctx, self.owner, query="torque")[0]["found"])

    def test_bad_files_are_refused_or_kept_without_words(self) -> None:
        for bad in ({"filename": "a.txt", "content_base64": "%%%"}, {"filename": "a.txt", "content_base64": ""}, {"filename": "a.txt"}):
            with self.assertRaises(ValueError):
                self.svc.add_document(*self.ctx, self.owner, {**bad, "folder_id": self.folder()})
        doc = self.add(name="../../etc/pass\x00wd.docx", content=b"not a zip")
        self.assertNotIn("/", doc["filename"])
        self.assertFalse(doc["searchable"])
        keys = self.app.storage.list_keys(self.tid)
        self.assertTrue(keys and all(k.startswith("dms/doc_") and ".." not in k for k in keys))

    def test_folder_access_covers_subfolders(self) -> None:
        clerk = self.person("clerk@x.in", "Clerk", "DocumentAdmin")
        hr = self.person("hr@x.in", "Meena", "HRManager", "DocumentAdmin")
        sub = self.svc.create_folder(*self.ctx, self.owner, {"name": "Salaries", "parent_id": self.folder("People")})["id"]
        doc = self.add(folder_id=sub, title="Pay revision", content=b"secret pay")
        self.assertNotIn("Salaries", [f["name"] for f in self.svc.list_folders(*self.ctx, clerk)])
        self.assertEqual(self.svc.list_documents(*self.ctx, clerk, query="secret"), [])
        for attempt in (self.svc.get_document, self.svc.read_file):
            with self.assertRaises(KeyError):
                attempt(*self.ctx, clerk, doc["id"])
        with self.assertRaises(KeyError):
            self.svc.update_document(*self.ctx, clerk, self.add()["id"], {"title": "x", "folder_id": sub})
        self.assertEqual(self.svc.get_document(*self.ctx, hr, doc["id"])["title"], "Pay revision")

    def test_attachments_follow_the_record(self) -> None:
        sales, stores = self.person("s@x.in", "Ravi", "SalesManager"), self.person("w@x.in", "Store", "WarehouseManager")
        customer = self.sales.create_customer(*self.ctx, "C1", "Acme")["id"]
        doc = self.add(sales, entity_type="customer", entity_id=customer)
        self.assertEqual(doc["records"][0]["name"], "Acme")
        self.assertTrue(doc["can_edit"])
        self.assertEqual(self.svc.read_file(*self.ctx, stores, doc["id"])["filename"], "note.txt")  # may read sales too
        with self.assertRaises(PermissionError):
            self.svc.update_document(*self.ctx, stores, doc["id"], {"title": "mine now"})
        with self.assertRaises(PermissionError):
            self.svc.record_panel(*self.ctx, self.person("hr@x.in", "Meena", "HRManager"), "customer", customer)
        with self.assertRaises(PermissionError):
            self.add(sales, folder_id=self.folder())  # the library itself needs dms.write

    def test_files_on_private_records_stay_private(self) -> None:
        self.app.db.execute("CREATE TABLE hrms_test (id TEXT, tenant_id TEXT, company_id TEXT, code TEXT, created_at TEXT)")
        self.app.db.execute("INSERT INTO hrms_test VALUES ('e1', ?, ?, 'E1', '2026')", self.ctx)
        self.svc._table_names = None
        self.svc.register_record_type("employee", "Employee", "hrms_test", "code", permission="hrms.read")
        doc = self.add(title="Offer letter")
        self.svc.link_document(*self.ctx, self.owner, doc["id"], {"entity_type": "employee", "entity_id": "e1"})
        self.assertEqual(self.svc.list_documents(*self.ctx, self.person("d@x.in", "Docs", "DocumentAdmin")), [])
        customer = self.sales.create_customer(*self.ctx, "C1", "Acme")["id"]
        with self.assertRaisesRegex(ValueError, "employee"):
            self.svc.share_document(*self.ctx, self.owner, doc["id"], {"party_kind": "customer", "party_id": customer})

    def test_archive_and_folder_delete(self) -> None:
        doc = self.add()
        self.svc.set_document_status(*self.ctx, self.owner, doc["id"], {"status": "archived"})
        self.assertEqual(self.svc.list_documents(*self.ctx, self.owner), [])
        self.assertEqual(len(self.svc.list_documents(*self.ctx, self.owner, status="archived")), 1)
        with self.assertRaisesRegex(ValueError, "Move everything"):
            self.svc.delete_folder(*self.ctx, self.owner, self.folder())


class NoticeTests(DmsCase):
    def inbox(self, who):
        return [n["subject"] for n in self.svc.inbox(*self.ctx, who)["notifications"]]

    def test_mentions_reach_only_people_who_may_see_the_record(self) -> None:
        ravi, meena = self.person("r@x.in", "Ravi Kumar", "SalesManager"), self.person("m@x.in", "Meena", "HRManager")
        short = self.person("r2@x.in", "Ravi", "SalesManager")
        customer = self.sales.create_customer(*self.ctx, "C1", "Acme")["id"]
        res = self.svc.add_comment(*self.ctx, self.owner, {"entity_type": "customer", "entity_id": customer, "body": "@ravi kumar call them. @Meena too"})
        self.assertEqual(res["not_told"], ["Meena"])
        self.assertEqual(self.inbox(ravi), ["Asha Rao mentioned you on Customer C1"])
        self.assertEqual(self.inbox(short) + self.inbox(meena), [])
        with self.assertRaises(PermissionError):
            self.svc.edit_comment(*self.ctx, ravi, res["id"], {"body": "changed"})
        self.svc.delete_comment(*self.ctx, self.owner, res["id"])
        shown = self.svc.record_panel(*self.ctx, ravi, "customer", customer)["comments"][0]
        self.assertEqual((shown["deleted"], shown["body"]), (True, ""))

    def test_approval_notices_and_mute(self) -> None:
        buyer, cfo = self.person("b@x.in", "Buyer", "ProcurementManager"), self.person("c@x.in", "Chief", "CFO")
        req = self.app.approvals.request_approval(self.tid, "purchase_order", "po1", buyer.id, amount=250000, summary="PO-1")
        self.assertEqual(self.inbox(cfo), ["Approval needed: PO-1"])
        self.assertEqual(self.inbox(buyer), [])
        self.app.approvals.decide(self.tid, req["id"], cfo.id, "approved", "Fine")
        self.assertEqual(self.inbox(buyer), ["PO-1: approved"])
        self.svc.save_preferences(*self.ctx, cfo, {"muted": ["approval_requested"]})
        self.app.approvals.request_approval(self.tid, "purchase_order", "po2", buyer.id, summary="PO-2")
        self.assertEqual(self.inbox(cfo), ["Approval needed: PO-1"])

    def test_low_stock_is_told_once_until_read(self) -> None:
        item = self.inv.create_item(*self.ctx, "NUT", "Nut", standard_cost=1, reorder_level=100)["id"]
        self.inv.record_stock_movement(*self.ctx, item, self.main, 90, unit_cost=1)
        for _ in range(3):
            self.inv.record_stock_movement(*self.ctx, item, self.main, -5)
        self.assertEqual(self.inbox(self.owner), ["Nut is running low"])
        self.svc.mark_read(self.tid, self.owner)
        self.inv.record_stock_movement(*self.ctx, item, self.main, -5)
        self.assertEqual(len(self.inbox(self.owner)), 2)

    def test_outside_channels_say_not_connected_then_send(self) -> None:
        self.sales.create_customer(*self.ctx, "C1", "Acme", email="a@acme.in")
        setting = {"in_app": False, "email": True, "subject": "Invoice {number}", "body": "Pay {amount} {unknown}"}
        self.svc.save_notice_setting(*self.ctx, self.owner, "customer_invoice", setting)
        customer = self.sales.list_customers(*self.ctx)[0]["id"]
        line = [{"description": "x", "qty": 1, "unit_price": 100000, "tax_rate": 0}]
        self.fin.create_ar_invoice(*self.ctx, customer, "Acme", line)
        self.assertEqual(self.svc.notice_settings(*self.ctx)["outbox"][0]["status"], "not_connected")
        with mock.patch.dict(os.environ, {"ERP_SMTP_HOST": "mail.x", "ERP_SMTP_FROM": "erp@x.in"}), mock.patch.object(channels, "_send_email") as send:
            self.fin.create_ar_invoice(*self.ctx, customer, "Acme", line)
            send.side_effect = [OSError("down"), None]
            self.assertEqual([self.svc.send_waiting(), self.svc.send_waiting(), self.svc.send_waiting()], [0, 1, 0])
        self.assertEqual(send.call_args[0][0]["recipient"], "a@acme.in")
        self.assertEqual(send.call_args[0][0]["body"], "Pay ₹1,00,000.00")

    def test_summary_once_a_day(self) -> None:
        self.svc.save_preferences(*self.ctx, self.owner, {"digest": "daily", "digest_hour": 9})
        at = lambda day, hour: dt.datetime(2027, 1, day, hour)  # noqa: E731
        self.assertEqual([self.svc.summary_if_due(*self.ctx, self.owner, at(*x)) for x in ((4, 8), (4, 9), (4, 18), (5, 10))], [False, True, False, True])

    def test_expiry_is_told_once(self) -> None:
        self.add(title="Licence", expiry_date=(dt.date.today() + dt.timedelta(days=5)).isoformat())
        self.assertTrue(self.inbox(self.owner)[0].startswith("Licence expires on"))
        self.svc._expiry_checked.clear()
        self.svc.mark_read(self.tid, self.owner)
        self.assertEqual(len(self.inbox(self.owner)), 1)

    def test_text_helpers(self) -> None:
        self.assertEqual([rupees(x) for x in (0, 999, 123456.5, 12345678)], ["₹0.00", "₹999.00", "₹1,23,456.50", "₹1,23,45,678.00"])
        self.assertEqual(fill("{a.__class__} {b}{c}", {"b": "{c}", "c": 1}), "{a.__class__} {c}1")

    def test_an_api_key_stays_inside_its_scopes(self) -> None:
        key = self.app.auth.create_api_key(self.tid, self.owner.id, "k", ["inventory.read"])["api_key"]
        customer = self.sales.create_customer(*self.ctx, "C1", "Acme")["id"]
        self.assertEqual(self.call("GET", f"/api/v1/dms/record?type=customer&id={customer}", **{"X-API-Key": key})[0], 403)
        self.assertEqual(self.call("GET", f"/api/v1/dms/record?type=item&id={self.item}", **{"X-API-Key": key})[0], 200)


class PortalCase(DmsCase):
    """Two customers and two suppliers with the same kinds of records, so every test can reach for the other one's."""
    support = False  # tickets are kept by this module, as when Support is not installed

    def setUp(self) -> None:
        super().setUp()
        if not self.support:
            self.app.services.pop("cmms", None)
        elif not hasattr(self.app.services.get("cmms"), "portal_create_ticket"):
            self.skipTest("Support is not installed")
        self.svc.save_portal_settings(*self.ctx, self.owner, {"customer_on": True, "supplier_on": True})
        self.a, self.b = self.customer("ALPHA"), self.customer("BRAVO")
        self.x, self.y = self.supplier("XRAY"), self.supplier("YANKEE")

    def login(self, kind, party, name):
        email = f"{name.lower()}@out.in"
        link = self.svc.invite(*self.ctx, self.owner, {"kind": kind, "party_id": party, "full_name": f"{name} person", "email": email})["invite"]
        status, res = self.call("POST", "/api/v1/portal/invitation/accept", {"token": link, "password": PASSWORD})
        self.assertEqual(status, 200, res)
        return {"token": res["token"], "email": email, "party": party, "name": name}

    def share(self, kind, party, name):
        doc = self.add(title=f"{name} file", content=name.encode())["id"]
        self.svc.share_document(*self.ctx, self.owner, doc, {"party_kind": kind, "party_id": party})
        return doc

    def customer(self, name):
        party = self.sales.create_customer(*self.ctx, name, f"{name} Ltd")["id"]
        line = {"item_id": self.item, "description": f"{name} rods", "qty": 5, "unit_price": 20}
        quote = self.sales.create_quotation(*self.ctx, party, [line])["id"]
        order = self.sales.create_sales_order(*self.ctx, party, [line], warehouse_id=self.main)["id"]
        invoice = self.sales.deliver_and_invoice(*self.ctx, order, self.main, "VRL", f"{name}-LR")["invoice"]
        self.fin.record_payment(*self.ctx, "inbound", "customer", party, 50, invoice_id=invoice["id"], reference=f"{name}-UTR")
        me = self.login("customer", party, name)
        ticket = self.portal(me, "POST", "/tickets", {"subject": f"{name} help", "description": "Broken"})["id"]
        return {**me, "quote": quote, "order": order, "invoice": invoice["id"], "ticket": ticket, "doc": self.share("customer", party, name)}

    def supplier(self, name):
        party = self.proc.create_vendor(*self.ctx, name, f"{name} Works")["id"]
        po = self.proc.create_po(*self.ctx, party, [{"item_id": self.item, "description": f"{name} rods", "qty": 10, "unit_cost": 10}])
        rfq = self.svc.create_price_request(*self.ctx, self.owner, {"title": f"{name} need", "vendor_ids": [party], "items": [{"item_id": self.item, "qty": 3}]})["id"]
        me = self.login("supplier", party, name)
        self.portal(me, "POST", f"/price-requests/{rfq}/reply", {"unit_price_total": 777, "lead_time_days": 3, "notes": f"{name} price"})
        self.portal(me, "POST", "/supplier-invoices", {"po_id": po["id"], "invoice_no": f"{name}-1", "invoice_date": "2026-12-01", "amount": 118})
        return {**me, "po": po["id"], "line": po["lines"][0]["id"], "rfq": rfq, "doc": self.share("supplier", party, name)}

    def portal(self, me, method, path, body=None, expect=200):
        status, res = self.call(method, "/api/v1/portal" + path, body, me["token"] if me else "", "Portal")
        self.assertEqual(status, expect, (path, res))
        return res


class PortalIsolationTests(PortalCase):
    CUSTOMER_LISTS = ("/home", "/documents", "/quotes", "/orders", "/invoices", "/statement", "/tickets")
    SUPPLIER_LISTS = ("/home", "/documents", "/price-requests", "/purchase-orders", "/supplier-invoices", "/payments")

    def test_lists_show_only_your_own(self) -> None:
        for me, other, paths in ((self.a, self.b, self.CUSTOMER_LISTS), (self.b, self.a, self.CUSTOMER_LISTS), (self.x, self.y, self.SUPPLIER_LISTS), (self.y, self.x, self.SUPPLIER_LISTS)):
            for path in paths:
                shown = json.dumps(self.portal(me, "GET", path))
                self.assertNotIn(other["name"], shown, path)
                for key in ("party", "quote", "order", "invoice", "ticket", "doc", "po", "rfq"):
                    if key in other:
                        self.assertNotIn(other[key], shown, path)
            self.assertGreaterEqual(sum(me["name"] in json.dumps(self.portal(me, "GET", p)) for p in paths), len(paths) - 2)

    def test_every_address_with_an_id_refuses_someone_elses(self) -> None:
        bodies = {
            "/documents/{id}": ("doc", None), "/quotes/{id}/reply": ("quote", {"response": "accepted"}), "/invoices/{id}": ("invoice", None), "/tickets/{id}": ("ticket", None),
            "/tickets/{id}/reply": ("ticket", {"text": "hi"}), "/price-requests/{id}/reply": ("rfq", {"unit_price_total": 1, "lead_time_days": 1}), "/purchase-orders/{id}/reply": ("po", {"response": "accepted"}),
            "/purchase-orders/{id}/shipments": ("po", {"ship_date": "2026-12-01", "arrival_date": "2026-12-02", "lines": [{"line_id": "LINE", "qty": 1}]}),
        }
        routes = [r for r in self.app.router.routes if r.template.startswith("/api/v1/portal") and "{id}" in r.template]
        self.assertEqual({r.template[len("/api/v1/portal"):] for r in routes}, {*bodies, "/print/{type}/{id}"})  # a new address must be added here
        everyone = (self.a, self.b, self.x, self.y)
        printed = [("GET", f"/print/{kind}/{{id}}", key, None) for kind, key in (("invoice", "invoice"), ("quotation", "quote"), ("sales_order", "order"), ("purchase_order", "po"), ("receipt", "invoice"), ("challan", "order"))]
        for method, path, key, body in [(r.method, r.template[len("/api/v1/portal"):], *bodies.get(r.template[len("/api/v1/portal"):], ("", None))) for r in routes] + printed:
            body = json.loads(json.dumps(body).replace("LINE", self.x["line"]))
            for owner in (p for p in everyone if key in p):
                for me in (p for p in everyone if p is not owner):
                    status, res = self.call(method, "/api/v1/portal" + path.replace("{id}", owner[key]), body, me["token"], "Portal")
                    self.assertIn(status, (403, 404), (path, me["name"], owner["name"], res))
        self.assertEqual({r["status"] for r in self.app.db.fetchall("SELECT status FROM sales_quotations")}, {"sent"})
        for table, count in (("dms_po_replies", 0), ("dms_asns", 0), ("dms_portal_messages", 0), ("proc_rfq_quotes", 2)):
            self.assertEqual(len(self.app.db.fetchall(f"SELECT * FROM {table}")), count, table)

    def test_ids_in_the_body_or_query_change_nothing(self) -> None:
        body = {"party_id": self.b["party"], "customer_id": self.b["party"], "company_id": "other", "tenant_id": "other", "subject": "Mine", "description": "x"}
        ticket = self.portal(self.a, "POST", f"/tickets?customer_id={self.b['party']}", body)["id"]
        self.assertIn(ticket, json.dumps(self.portal(self.a, "GET", "/tickets")))
        self.assertNotIn(ticket, json.dumps(self.portal(self.b, "GET", "/tickets")))
        for path in (f"/invoices?customer_id={self.b['party']}", f"/statement?party_id={self.b['party']}"):
            self.assertNotIn("BRAVO", json.dumps(self.portal(self.a, "GET", path)))
        self.portal(self.x, "POST", "/supplier-invoices", {"po_id": self.y["po"], "invoice_no": "Z", "invoice_date": "2026-12-01", "amount": 1}, 404)
        self.portal(self.x, "POST", f"/purchase-orders/{self.x['po']}/shipments", {"ship_date": "2026-12-01", "arrival_date": "2026-12-02", "lines": [{"line_id": self.y["line"], "qty": 1}]}, 400)

    def test_staff_and_portal_logins_never_mix(self) -> None:
        staff = self.staff_token(self.owner)
        open_paths = {"/sign-in", "/invitation", "/invitation/accept", "/sign-out"}
        for route in self.app.router.routes:
            path = route.template.replace("{", "").replace("}", "")
            if route.template.startswith("/api/v1/portal"):
                if route.template[len("/api/v1/portal"):] not in open_paths:
                    for token, scheme in ((staff, "Bearer"), (staff, "Portal"), (self.a["token"], "Bearer"), ("", "Portal"), ("x" * 43, "Portal")):
                        self.assertEqual(self.call(route.method, path, {}, token, scheme)[0], 401, (path, scheme))
            elif route.require_auth:
                for scheme in ("Bearer", "Portal"):
                    self.assertEqual(self.call(route.method, path, {}, self.a["token"], scheme)[0], 401, path)
        self.assertEqual(self.call("POST", "/api/v1/auth/login", {"email": self.a["email"], "password": PASSWORD})[0], 401)
        self.assertEqual(self.call("POST", "/api/v1/portal/sign-in", {"email": "owner@x.in", "password": "Password1"})[0], 401)

    def test_another_company_or_tenant_stays_closed(self) -> None:
        second = self.app.tenancy.create_company(self.tid, "TWO", "Second")["id"]
        self.app.db.execute("UPDATE fin_ar_invoices SET company_id = ? WHERE id = ?", (second, self.a["invoice"]))
        self.assertEqual(self.portal(self.a, "GET", "/invoices")["invoices"], [])
        self.portal(self.a, "GET", f"/invoices/{self.a['invoice']}", expect=404)
        with self.assertRaises(Exception):
            self.svc.portal_account("other-tenant", self.a["token"])

    def test_a_printed_page_is_the_companys_own(self) -> None:
        for me, kind, key in ((self.a, "invoice", "invoice"), (self.a, "quotation", "quote"), (self.x, "purchase_order", "po")):
            shown = self.portal(me, "GET", f"/print/{kind}/{me[key]}")
            self.assertTrue(shown["party"]["name"].startswith(me["name"]))
            self.assertEqual(shown["company"]["missing"], [])
        self.portal(self.a, "GET", f"/print/sales_order/{self.a['order']}", expect=404)

    def test_a_switched_off_customer_cannot_sign_in(self) -> None:
        self.app.db.execute("UPDATE sales_customers SET is_active = 0 WHERE id = ?", (self.a["party"],))
        self.portal(self.a, "GET", "/home", expect=401)
        self.portal(self.b, "GET", "/home")

    def test_inside_information_stays_inside(self) -> None:
        shown = json.dumps([self.portal(self.a, "GET", p) for p in self.CUSTOMER_LISTS] + [self.portal(self.x, "GET", p) for p in self.SUPPLIER_LISTS] + [self.portal(self.a, "GET", f"/invoices/{self.a['invoice']}")])
        for word in ("commission", "credit_limit", "tenant_id", "journal", "standard_cost", "password", "vendor_score", "warehouse", "created_by", "storage_key"):
            self.assertNotIn(word, shown)

    def test_a_crash_inside_says_nothing(self) -> None:
        with mock.patch.object(self.svc, "customer_orders", side_effect=RuntimeError("SELECT secret")), self.assertLogs(level="ERROR"):
            self.assertNotIn("secret", json.dumps(self.portal(self.a, "GET", "/orders", expect=500)))


class PortalSignInTests(PortalCase):
    def sign_in(self, password=PASSWORD, email=None, ip="9.9.9.9"):
        return self.call("POST", "/api/v1/portal/sign-in", {"email": email or self.a["email"], "password": password}, ip=ip)

    def test_guessing_is_slowed_and_answers_do_not_differ(self) -> None:
        self.assertEqual(self.sign_in("wrong"), self.sign_in("wrong", "nobody@x.in"))
        for _ in range(7):
            self.sign_in("wrong")
        self.assertEqual(self.sign_in()[0], 403)
        self.assertEqual(self.sign_in(email=self.b["email"])[0], 200)

    def test_links_work_once_and_expire(self) -> None:
        link = self.svc.new_link(*self.ctx, self.owner, self.account(self.a))["invite"]
        self.portal(self.a, "GET", "/home", expect=401)  # the old session ended
        self.assertEqual(self.sign_in()[0], 401)
        accept = lambda t, p=PASSWORD: self.call("POST", "/api/v1/portal/invitation/accept", {"token": t, "password": p})[0]  # noqa: E731
        self.assertEqual([accept(link, "short"), accept(link), accept(link)], [400, 200, 404])
        late = self.svc.new_link(*self.ctx, self.owner, self.account(self.a))["invite"]
        self.app.db.execute("UPDATE dms_portal_tokens SET expires_at = '2020-01-01T00:00:00+00:00' WHERE purpose = 'invite'")
        self.assertEqual(accept(late), 404)
        self.assertEqual(self.call("GET", "/api/v1/portal/home", token=late, scheme="Portal")[0], 401)

    def account(self, me):
        return self.app.db.fetchone("SELECT id FROM dms_portal_accounts WHERE email = ?", (me["email"],))["id"]

    def test_switching_off_works_at_once(self) -> None:
        self.svc.disable_account(*self.ctx, self.owner, self.account(self.a))
        self.portal(self.a, "GET", "/home", expect=401)
        self.portal(self.b, "GET", "/home")
        self.svc.save_portal_settings(*self.ctx, self.owner, {"customer_on": False, "supplier_on": True})
        self.portal(self.b, "GET", "/home", expect=401)
        self.assertEqual(self.sign_in(email=self.b["email"])[0], 401)
        self.portal(self.x, "GET", "/home")

    def test_sign_out_and_new_password_end_sessions(self) -> None:
        second = self.sign_in()[1]["token"]
        fresh = self.portal(self.a, "POST", "/password", {"old_password": PASSWORD, "new_password": "Another-Horse-9"})["token"]
        self.portal({"token": second}, "GET", "/home", expect=401)
        self.portal({"token": fresh}, "POST", "/sign-out", {})
        self.portal({"token": fresh}, "GET", "/home", expect=401)

    def test_nothing_readable_is_stored(self) -> None:
        dump = json.dumps(self.app.db.fetchall("SELECT * FROM dms_portal_tokens") + self.app.db.fetchall("SELECT * FROM dms_portal_accounts") + self.app.db.fetchall("SELECT * FROM core_audit_logs"), default=str)
        for secret in (self.a["token"], PASSWORD):
            self.assertNotIn(secret, dump)

    def test_portals_start_switched_off(self) -> None:
        self.app.db.execute("DELETE FROM dms_portal_settings")
        self.assertEqual(self.sign_in()[0], 401)


class PortalIsolationWithSupportTests(PortalIsolationTests):
    support = True


class PortalWorkTests(PortalCase):
    def test_statement_agrees_with_invoices(self) -> None:
        s = self.portal(self.a, "GET", "/statement")
        self.assertEqual([(l["added"], l["taken_off"], l["balance"]) for l in s["lines"]], [(118.0, 0, 118.0), (0, 50.0, 68.0)])
        self.assertEqual(self.portal(self.a, "GET", "/invoices")["invoices"][0]["balance_due"], 68.0)
        self.assertEqual(self.portal(self.a, "GET", "/home")["balance"], 68.0)
        later = self.portal(self.a, "GET", "/statement?from=2099-01-01")
        self.assertEqual((later["opening"], later["closing"], later["lines"]), (68.0, 68.0, []))

    def test_what_we_owe_a_supplier_counts_debit_notes_and_advances(self) -> None:
        self.fin.create_ap_bill(*self.ctx, self.x["party"], "XRAY", [{"description": "Rods", "qty": 1, "unit_price": 1000, "tax_rate": 0}], vendor_invoice_no="X1")
        self.fin.create_ap_bill(*self.ctx, self.x["party"], "XRAY", [{"description": "Returned", "qty": 1, "unit_price": 200, "tax_rate": 0}], vendor_invoice_no="X2", bill_type="debit_note")
        self.fin.record_payment(*self.ctx, "outbound", "vendor", self.x["party"], 300)
        self.assertEqual(self.portal(self.x, "GET", "/home")["owed"], 500)
        self.assertEqual(self.portal(self.y, "GET", "/home")["owed"], 0)

    def test_quote_answer_once_and_hidden_until_approved(self) -> None:
        self.portal(self.a, "POST", f"/quotes/{self.a['quote']}/reply", {"response": "accepted", "note": "Go"})
        self.portal(self.a, "POST", f"/quotes/{self.a['quote']}/reply", {"response": "rejected"}, 400)
        big = self.sales.create_quotation(*self.ctx, self.a["party"], [{"item_id": self.item, "qty": 1, "unit_price": 10}], discount_pct=40, actor_id=self.owner.id)
        self.assertNotIn(big["id"], json.dumps(self.portal(self.a, "GET", "/quotes")))
        self.portal(self.a, "POST", f"/quotes/{big['id']}/reply", {"response": "accepted"}, 404)
        cfo = self.person("cfo@x.in", "Chief", "CFO")
        self.app.approvals.decide(self.tid, big["approval_request_id"], cfo.id, "approved")
        self.assertIn(big["id"], json.dumps(self.portal(self.a, "GET", "/quotes")))
        self.assertIn("ALPHA Ltd accepted quote", self.svc.inbox(*self.ctx, self.owner)["notifications"][-1]["subject"] + json.dumps(self.svc.inbox(*self.ctx, self.owner)["notifications"]))

    def test_an_old_quote_cannot_be_accepted(self) -> None:
        self.app.db.execute("UPDATE sales_quotations SET valid_until = '2020-01-01' WHERE id = ?", (self.a["quote"],))
        self.assertEqual(self.portal(self.a, "GET", "/quotes")["quotes"][0]["status"], "expired")
        self.portal(self.a, "POST", f"/quotes/{self.a['quote']}/reply", {"response": "accepted"}, 400)

    def test_help_requests_go_back_and_forth(self) -> None:
        self.svc.answer_request(*self.ctx, self.owner, self.a["ticket"], {"text": "On it", "close": True})
        seen = self.portal(self.a, "GET", f"/tickets/{self.a['ticket']}")
        self.assertEqual((seen["status"], seen["messages"][0]["text"], seen["messages"][0]["from_customer"]), ("closed", "On it", False))
        self.assertEqual(self.portal(self.a, "POST", f"/tickets/{self.a['ticket']}/reply", {"text": "Still broken"})["status"], "open")

    def test_support_module_takes_over_tickets(self) -> None:
        desk = mock.Mock(spec=["portal_create_ticket", "portal_list_tickets", "portal_get_ticket", "portal_reply"])
        desk.portal_create_ticket.return_value = {"id": "t1", "number": "T-1", "subject": "s", "internal_note": "rude customer"}
        desk.portal_list_tickets.return_value = []
        with mock.patch.dict(self.app.services, {"cmms": desk}):
            res = self.portal(self.a, "POST", "/tickets", {"subject": "s", "description": "d"})
        self.assertEqual(desk.portal_create_ticket.call_args[0][:3], (self.tid, self.cid, self.a["party"]))
        self.assertNotIn("internal_note", res)

    def test_unapproved_orders_stay_hidden(self) -> None:
        po = self.proc.create_po(*self.ctx, self.x["party"], [{"item_id": self.item, "qty": 100000, "unit_cost": 10}])
        self.assertEqual(po["status"], "pending_approval")
        self.assertNotIn(po["id"], json.dumps(self.portal(self.x, "GET", "/purchase-orders")))
        self.portal(self.x, "POST", f"/purchase-orders/{po['id']}/reply", {"response": "accepted"}, 404)

    def test_price_reply_can_be_changed_until_closed(self) -> None:
        reply = {"unit_price_total": 700, "freight_cost": 20, "lead_time_days": 2}
        self.portal(self.x, "POST", f"/price-requests/{self.x['rfq']}/reply", reply)
        asked = next(r for r in self.svc.list_price_requests(*self.ctx)["requests"] if r["id"] == self.x["rfq"])
        self.assertEqual([p["landed_total"] for p in asked["prices"]], [720.0])
        self.svc.decide_price_request(*self.ctx, self.owner, self.x["rfq"], {"decision": "awarded", "vendor_id": self.x["party"]})
        self.portal(self.x, "POST", f"/price-requests/{self.x['rfq']}/reply", reply, 400)
        self.assertEqual(self.portal(self.x, "GET", "/price-requests")["requests"][0]["state"], "won")

    def test_shipment_then_receipt_then_bill(self) -> None:
        send = lambda qty, code=200: self.portal(self.x, "POST", f"/purchase-orders/{self.x['po']}/shipments", {"ship_date": "2026-12-01", "arrival_date": "2026-12-02", "lines": [{"line_id": self.x["line"], "qty": qty}]}, code)  # noqa: E731
        send(4)
        send(7, 400)
        self.assertEqual(self.portal(self.x, "GET", "/purchase-orders")["orders"][0]["lines"][0]["to_send"], 6)
        grn = self.proc.receive_grn(*self.ctx, self.x["po"], self.main, [{"item_id": self.item, "qty_received": 4}])
        order = self.portal(self.x, "GET", "/purchase-orders")["orders"][0]
        self.assertEqual((order["shipments"][0]["status"], order["lines"][0]["to_send"]), ("arrived", 6))

        invoice = next(i for i in self.svc.portal_waiting(*self.ctx)["invoices"] if i["invoice_no"] == "XRAY-1")
        self.assertEqual(invoice["receipts"][0]["expected"], 47.2)
        with self.assertRaisesRegex(ValueError, "these goods come to"):
            self.svc.accept_supplier_invoice(*self.ctx, self.owner, invoice["id"], {"grn_id": grn["id"]})
        self.svc.accept_supplier_invoice(*self.ctx, self.owner, invoice["id"], {"grn_id": grn["id"], "accept_difference": True})
        with self.assertRaisesRegex(ValueError, "already"):
            self.svc.accept_supplier_invoice(*self.ctx, self.owner, invoice["id"], {"grn_id": grn["id"], "accept_difference": True})
        self.assertEqual(self.portal(self.x, "GET", "/payments")["bills"][0]["balance_due"], 47.2)
        self.assertEqual(self.portal(self.y, "GET", "/payments")["bills"], [])

    def test_invoice_files_are_checked(self) -> None:
        base = {"po_id": self.x["po"], "invoice_date": "2026-12-01", "amount": 10}
        self.portal(self.x, "POST", "/supplier-invoices", {**base, "invoice_no": "xray-1"}, 400)  # sent before
        for name, content in (("a.html", b"<script>"), ("a.pdf", b"<script>"), ("a.svg", b"<svg/>")):
            self.portal(self.x, "POST", "/supplier-invoices", {**base, "invoice_no": "N", **upload(name, content)}, 400)
        self.portal(self.x, "POST", "/supplier-invoices", {**base, "invoice_no": "N", **upload("a.pdf", b"%PDF-1.4 x")})
        files = self.svc.record_panel(*self.ctx, self.owner, "purchase_order", self.x["po"])["documents"]
        self.assertEqual(files[0]["title"], "Invoice N, XRAY Works")

    def test_strange_input_is_refused_politely(self) -> None:
        for path, body in (("/tickets", {"subject": {"a": 1}, "description": ["x"], "priority": "huge"}), (f"/purchase-orders/{self.x['po']}/shipments", {"ship_date": "2026-12-01", "arrival_date": "2026-12-02", "lines": ["x"]}),
                           ("/supplier-invoices", {"po_id": self.x["po"], "invoice_no": "Q", "invoice_date": "2026-12-01", "amount": "NaN"})):
            me = self.a if path == "/tickets" else self.x
            self.portal(me, "POST", path, body, 400)

    def test_sharing_stops_when_unshared(self) -> None:
        got = self.portal(self.a, "GET", f"/documents/{self.a['doc']}")
        self.assertEqual(base64.b64decode(got["content_base64"]), b"ALPHA")
        self.svc.share_document(*self.ctx, self.owner, self.a["doc"], {"party_kind": "customer", "party_id": self.a["party"]}, on=False)
        self.portal(self.a, "GET", f"/documents/{self.a['doc']}", expect=404)

    def test_sample_data_loads_once(self) -> None:
        self.app.db.execute("DELETE FROM dms_documents")
        self.app.db.execute("UPDATE sales_customers SET email = 'new@c.in'")
        token = self.staff_token(self.owner)
        status, res = self.call("POST", "/api/v1/dms/sample-data", {}, token)
        self.assertEqual(status, 200, res)
        self.assertIn("customer", res["invites"])
        self.assertEqual(self.call("POST", "/api/v1/dms/sample-data", {}, token)[0], 400)


if __name__ == "__main__":
    unittest.main()
