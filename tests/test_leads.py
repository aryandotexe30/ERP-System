from __future__ import annotations

import base64
import datetime as dt
import json
import time
from typing import Any, Dict, List
from unittest import mock

from packages.modules.leads import contact_page, engines, nearby
from packages.modules.leads.service import same_name
from packages.modules.leads.web import businesses, one_quantity
from tests.test_manufacturing import ManufacturingCase

TODAY = dt.date.today()


def ago(days: int) -> str:
    return (TODAY - dt.timedelta(days=days)).isoformat()


class StandInAI:
    """Takes the AI service's place, with the shape leads rely on."""

    def __init__(self) -> None:
        self.off = ""
        self.sent: List[Any] = []
        self.result: Any = {}

    def actor(self, user: Dict[str, Any]) -> Dict[str, Any]:
        return user

    def why_not(self, tid: str, who: Any) -> str:
        return self.off

    why_not_web = why_not

    def look_up(self, tid: str, who: Any, purpose: str, task: str, question: str, about: str = "") -> Any:
        self.sent.append((purpose, question))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def ask(self, tid: str, who: Any, purpose: str, instructions: str, material: str, files: Any = (), schema: Any = None, max_tokens: int = 0) -> Any:
        self.sent.append((purpose, material))
        return self.result


def page(text: str, *sources: int, kind: str = "finding", unsure: bool = False) -> Dict[str, Any]:
    return {"kind": kind, "heading": "", "text": text, "unsure": unsure, "sources": list(sources)}


class TestLeads(ManufacturingCase):
    def setUp(self) -> None:
        super().setUp()
        self.leads, self.sales = self.app.services["leads"], self.app.services["sales"]
        self.ai = self.app.services["ai"] = StandInAI()
        self.user = self.app.auth.get_user(self.tid, self.maker)
        self.tokens = {"Admin": self.app.auth.issue_jwt(self.user)}
        for role in ("Viewer", "WarehouseManager", "SalesManager"):
            self.tokens[role] = self.app.auth.issue_jwt(self.app.auth.create_user(self.tid, f"{role}@x.in", role, "Password1", [role]))

    def call(self, method: str, path: str, body: Any = None, who: str = "Admin", status: int = 200, query: Any = None) -> Any:
        code, _, raw = self.app.handle_api(method, f"/api/v1/leads{path}", query or {}, {"Authorization": f"Bearer {self.tokens[who]}"}, body)
        self.assertEqual(code, status, raw)
        return json.loads(raw)

    def new(self, name: str = "Asha Plastics", **more: Any) -> str:
        return self.leads.create(*self.ctx, {"company_name": name, **more}, self.maker)["id"]

    def one(self, lead: str) -> Dict[str, Any]:
        return self.leads.get_lead(*self.ctx, lead, self.user)

    def next(self, lead: str) -> Any:
        step = self.one(lead)["next"]
        return step["key"], step["due_on"], step["late"]

    def wait(self, read: Any) -> Any:
        for _ in range(200):
            job = read()
            if job and job["status"] != "running":
                return job
            time.sleep(0.01)
        self.fail("The job never finished")

    # ── One lead from first sight to the order ─────────────────────────────
    def test_a_lead_becomes_an_order_and_stays_one_lead(self) -> None:
        lead = self.new(source="referral", phone="98200 11223", received_on=ago(3))
        self.assertEqual(self.next(lead), ("contact", ago(3), True))  # asked three days ago, and nobody called
        self.leads.add_contact(*self.ctx, lead, {"kind": "call", "outcome": "no_answer", "happened_on": ago(1)}, self.maker)
        self.assertEqual(self.next(lead), ("contact", ago(0), False))  # tried once, again a day later
        self.leads.add_contact(*self.ctx, lead, {"kind": "call", "outcome": "interested", "ask_again_on": ago(-5)}, self.maker)
        self.assertEqual(self.next(lead), ("need", ago(-5), False))    # the date agreed with them goes first
        self.leads.update(*self.ctx, lead, {"item_id": self.fg, "qty": 500, "estimated_value": 9000, "need": "Boxes"}, self.maker)
        self.assertEqual(self.next(lead)[0], "deal")
        deal = self.leads.convert(*self.ctx, lead, self.maker)["deal_id"]
        saved = self.sales.get_deal(*self.ctx, deal)
        self.assertEqual((saved["lead_id"], saved["item_id"], float(saved["qty"]), float(saved["value"]), saved["application"]), (lead, self.fg, 500, 9000, "Boxes"))
        self.assertEqual(self.next(lead)[0], "sample")
        trial = self.sales.save_trial(*self.ctx, deal, {"kind": "sample", "description": "x", "follow_up_on": ago(-4)}, self.maker)["trials"][0]["id"]
        self.sales.save_trial(*self.ctx, deal, {"result": "passed"}, self.maker, trial)
        self.assertEqual(self.next(lead)[0], "quote")
        quote = self.sales.quote_deal(*self.ctx, deal, {"unit_price": 20, "state_code": "27"}, self.maker)
        self.assertEqual(self.next(lead)[0], "follow")
        self.sales.receive_deal_po(*self.ctx, deal, {"customer_po_no": "1", "quote_id": quote["id"]}, self.maker)
        rows = self.leads.list_leads(*self.ctx)
        self.assertEqual([(r["id"], r["outcome"], r["value"]) for r in rows], [(lead, "won", 10000.0)])
        for again in (lambda: self.leads.convert(*self.ctx, lead, self.maker), lambda: self.leads.close(*self.ctx, lead, "Price", self.maker)):
            with self.assertRaisesRegex(ValueError, "deal now"):
                again()

    def test_steps_can_be_ticked_moved_and_left_out(self) -> None:
        lead = self.new(source="found")
        self.assertEqual(self.next(lead)[:2], ("check", ago(-1)))
        self.leads.set_step(*self.ctx, lead, "check", {"due_on": ago(2)}, self.maker)
        self.assertEqual(self.next(lead), ("check", ago(2), True))
        self.leads.set_step(*self.ctx, lead, "check", {"skipped": True}, self.maker)
        self.assertEqual(self.next(lead)[0], "contact")
        self.leads.set_step(*self.ctx, lead, "check", {"skipped": False, "done": True}, self.maker)
        self.assertEqual(self.one(lead)["plan"][0]["state"], "done")
        with self.assertRaisesRegex(ValueError, "record"):
            self.leads.set_step(*self.ctx, lead, "order", {"done": True}, self.maker)

    def test_closing_needs_a_reason_and_do_not_contact_is_kept(self) -> None:
        lead = self.new(phone="9820011223")
        with self.assertRaisesRegex(ValueError, "why"):
            self.leads.close(*self.ctx, lead, " ", self.maker)
        self.leads.close(*self.ctx, lead, "Price", self.maker)
        self.assertEqual((self.one(lead)["outcome"], self.one(lead)["closed_on"]), ("lost", ago(0)))
        self.leads.reopen(*self.ctx, lead, self.maker)
        self.leads.close(*self.ctx, lead, "Asked us to stop", self.maker, no_contact=True)
        self.assertIsNone(self.one(lead)["messages"])
        with self.assertRaisesRegex(ValueError, "not to contact"):
            self.leads.reopen(*self.ctx, lead, self.maker)
        with self.assertRaisesRegex(ValueError, "not to contact"):
            self.leads.advise(*self.ctx, self.user, lead)

    def test_the_same_business_is_noticed(self) -> None:
        self.assertEqual(same_name("M/s. ASHA Plastics Pvt. Ltd."), same_name("Asha Plastics"))
        self.new(phone="+91 98200 11223")
        for twin in ({"company_name": "ASHA PLASTICS PVT LTD"}, {"company_name": "Other", "phone": "09820011223"}):
            with self.assertRaisesRegex(ValueError, "open lead for Asha"):
                self.leads.create(*self.ctx, twin, self.maker)
        self.leads.create(*self.ctx, {"company_name": "Asha Plastics", "anyway": True}, self.maker)
        known = self.sales.create_customer(*self.ctx, "C1", "Bela Foods")["id"]
        self.assertEqual(self.one(self.new("Bela Foods Ltd"))["customer_id"], known)

    def test_leads_and_deals_entered_elsewhere_count_too(self) -> None:
        plain = self.sales.create_lead(*self.ctx, "Walk-in", phone="9811111111")["id"]
        cust = self.sales.create_customer(*self.ctx, "C1", "Known")["id"]
        deal = self.sales.create_deal(*self.ctx, {"customer_id": cust, "application": "x", "value": 500}, self.maker)["id"]
        rows = {r["id"]: r for r in self.leads.list_leads(*self.ctx)}
        self.assertEqual((rows[plain]["next"]["key"], rows[deal]["source"], rows[deal]["deal_only"]), ("contact", "customer", True))
        self.leads.add_contact(*self.ctx, deal, {"kind": "call", "outcome": "reached"}, self.maker)
        self.leads.update(*self.ctx, plain, {"city": "Pune"}, self.maker)
        self.assertEqual((self.one(plain)["city"], self.one(deal)["tries"]), ("Pune", 1))

    def test_score_is_the_sum_of_what_is_shown(self) -> None:
        lead = self.one(self.new(source="referral", phone="9820011223", email="a@b.in", item_id=self.fg, qty=5, needed_by=ago(-30)))
        self.assertEqual((lead["score"], lead["level"]), (90, "hot"))  # all but the 10 for what they said
        self.assertEqual(sum(p["points"] for p in lead["score_parts"]), 90)
        self.assertEqual(sum(p["of"] for p in lead["score_parts"]), 100)
        self.assertEqual(self.one(self.new("Cold", source="found"))["score"], 5)

    # ── Where leads come from ──────────────────────────────────────────────
    def order(self, customer: str, item: str, back: int, qty: float = 10) -> None:
        order = self.sales.create_sales_order(*self.ctx, customer, [{"item_id": item, "qty": qty, "unit_price": 10}], reserve_stock=False)["id"]
        self.app.db.execute("UPDATE sales_orders SET created_at = ? WHERE id = ?", (f"{ago(back)}T06:00:00+00:00", order))

    def test_own_records_point_to_people_who_could_buy_again(self) -> None:
        names = ["Stopped", "Steady", "Both1", "Both2"]
        who = {n: self.sales.create_customer(*self.ctx, n, n)["id"] for n in names}
        for back in (200, 170, 140, 110):
            self.order(who["Stopped"], self.fg, back)
        for name in names[1:]:
            for back in (100, 70, 40, 10):
                self.order(who[name], self.raw, back)
        for name in ("Both1", "Both2"):
            self.order(who[name], self.sub, 5)
        found = self.leads.from_records(*self.ctx)
        self.assertEqual([r["origin"] for r in found], [f"stopped:{who['Stopped']}"])  # two who buy both are too few to say anything
        self.assertIn("usually every 30 days. Nothing for 110 days", found[0]["why"])
        who["Both3"] = self.sales.create_customer(*self.ctx, "Both3", "Both3")["id"]
        self.order(who["Both3"], self.raw, 9), self.order(who["Both3"], self.sub, 9)
        also = next(r for r in self.leads.from_records(*self.ctx) if r["kind"] == "also")
        self.assertEqual((also["name"], also["data"]["item_id"], also["worth"]), ("Steady", self.sub, 100))
        self.assertIn("3 of the 3 other customers", also["why"])
        lead = self.leads.take_record(*self.ctx, f"stopped:{who['Stopped']}", True, self.maker)["id"]
        self.assertEqual((self.one(lead)["source"], self.one(lead)["customer_id"], self.one(lead)["value"]), ("customer", who["Stopped"], 100))
        self.leads.take_record(*self.ctx, also["origin"], False, self.maker)
        self.assertEqual(self.leads.from_records(*self.ctx), [])

    def test_a_buyer_for_one_season_has_not_stopped(self) -> None:
        cust = self.sales.create_customer(*self.ctx, "P", "Paint shop")["id"]
        for back in (480, 465, 450, 120, 105, 90):
            self.order(cust, self.fg, back)
        self.assertEqual(self.leads.from_records(*self.ctx), [])

    def test_knowing_the_need_does_not_pass_over_the_first_call(self) -> None:
        lead = self.new(source="web", item_id=self.fg, qty=5, need="Boxes", needed_by=ago(-9))
        self.assertEqual(self.next(lead)[0], "contact")
        said = self.one(lead)["messages"]
        self.assertNotIn("how much", said["en"])
        self.assertNotIn("के लिए के लिए", said["hi"])

    def test_an_old_loss_and_an_unanswered_quote_come_back(self) -> None:
        cust = self.sales.create_customer(*self.ctx, "C1", "Quoted")["id"]
        quote = self.sales.create_quotation(*self.ctx, cust, [{"item_id": self.fg, "qty": 2, "unit_price": 50}])["id"]
        self.app.db.execute("UPDATE sales_quotations SET created_at = ? WHERE id = ?", (f"{ago(20)}T06:00:00+00:00", quote))
        lost = {why: self.new(why, qty=3, product_name="Tape") for why in ("Price", "Not a real enquiry")}
        for why, lead in lost.items():
            self.leads.close(*self.ctx, lead, why, self.maker)
        self.assertEqual([r["origin"] for r in self.leads.from_records(*self.ctx)], [f"quote:{quote}"])
        self.app.db.execute("UPDATE lead_profiles SET closed_on = ?", (ago(120),))
        self.assertEqual({r["origin"] for r in self.leads.from_records(*self.ctx)}, {f"quote:{quote}", f"lost:{lost['Price']}"})
        again = self.leads.take_record(*self.ctx, f"lost:{lost['Price']}", True, self.maker)["id"]
        self.assertEqual(float(self.one(again)["qty"]), 3)

    def test_a_portal_file(self) -> None:
        self.new(phone="9820011223")
        rows = ["SENDER_NAME,SENDER_COMPANY,SENDER_MOBILE,SENDER_STATE,QUERY_PRODUCT_NAME,QUERY_TIME,Odd", "A,New One,+91-9811111111,Gujarat,FG,2026-12-01 10:22:31,x", "B,Else,9820011223,,,,", ",,9833333333,,,,", "C,Bad,9844444444,Atlantis,,,", "D,New one Pvt Ltd,,,,,"]
        body = {"name": "l.csv", "content": base64.b64encode("\n".join(rows).encode()).decode(), "source": "portal"}
        checked = self.call("POST", "/file/check", body)
        self.assertEqual((checked["ready_count"], [p["row"] for p in checked["problems"]], [p["row"] for p in checked["double"]], checked["ignored"]), (1, [4, 5], [3, 6], ["Odd"]))
        self.assertEqual(len(self.leads.list_leads(*self.ctx)), 1)
        self.assertEqual(self.call("POST", "/file", body), {"saved": 1, "left_out": 4})
        lead = next(r for r in self.leads.list_leads(*self.ctx) if r["title"] == "New One")
        self.assertEqual((lead["source"], lead["state_code"], lead["item_id"], lead["received_on"]), ("portal", "24", self.fg, "2026-12-01"))

    # ── AI ─────────────────────────────────────────────────────────────────
    def test_web_businesses_need_a_page_and_a_persons_yes(self) -> None:
        sources = [{"url": "https://a.example/x", "site": "a.example", "title": "About", "dated": "2026-11-01", "old": False}]
        self.ai.result = {"sources": sources, "cut_short": False, "findings": [
            page("Chitra Foods (Pune): Packs snacks. Probable need: Needs cartons closed", 0), page("No Page Ltd (Pune): Packs. Probable need: Maybe"), page("Just a sentence about tape", 0),
            page("Asha Plastics Ltd (Pune): Makes pipes. Probable need: Maybe", 0), page("chitra foods pvt ltd (Pune): Packs. Probable need: Again", 0), page("Nothing in Satara", kind="gap")]}
        self.assertEqual(len(businesses(self.ai.result)), 3)
        self.new()
        self.call("POST", "/found", {"what": "packing tape", "where": "Pune", "who_buys": "exporters"})
        job = self.wait(lambda: self.leads.found(*self.ctx, self.maker)["search"])
        self.assertEqual((job["result"]["found"], job["result"]["known"], job["result"]["left_out"]), (1, 2, 2))
        self.assertEqual(self.ai.sent, [("find_leads", "Which businesses in Pune use packing tape in their own work? Look at: exporters.")])
        self.assertEqual(len(self.leads.list_leads(*self.ctx)), 1)  # nothing is a lead yet
        found = self.leads.found(*self.ctx, self.maker)["found"][0]
        lead = self.one(self.call("POST", f"/found/{found['id']}", {"add": True})["id"])
        self.assertEqual((lead["title"], lead["by_ai"], lead["source_url"], lead["source_dated"], lead["found_on"], lead["phone"]), ("Chitra Foods", True, "https://a.example/x", "2026-11-01", found["created_at"][:10], ""))
        self.call("POST", f"/found/{found['id']}", {"add": True}, status=400)

    def test_what_google_finds_is_only_shown_and_added_one_by_one(self) -> None:
        self.ai.result = {"private": True, "cut_short": False, "suggestions": ["<b>chips</b>"], "sources": [{"url": "https://g.example/1", "site": "chitra.example", "title": "chitra.example", "dated": "", "old": False}],
                          "findings": [page("Chitra Foods (Pune): packs snacks. Probable need: cartons", 0), page("No Page (Pune): x. Probable need: y")]}
        for _ in range(2):  # the second search replaces the first
            self.call("POST", "/found", {"what": "packing tape", "where": "Pune", "who_buys": "exporters"})
            job = self.wait(lambda: self.leads.found(*self.ctx, self.maker)["search"])
        self.assertEqual(len(self.app.db.fetchall("SELECT id FROM lead_jobs WHERE kind = 'find'")), 1)
        self.assertEqual((job["result"]["findings"][0]["text"], self.leads.found(*self.ctx, self.maker)["found"], self.leads.list_leads(*self.ctx)), ("Chitra Foods (Pune): packs snacks. Probable need: cartons", [], []))
        self.assertIsNone(self.leads.found(*self.ctx, self.checker)["search"])
        self.assertIsNone(self.call("GET", "/found", who="SalesManager")["search"])
        pick = {"company_name": "Chitra Foods", "source": "found", "job_id": job["id"], "line": 0}
        self.call("POST", "/picked", pick, who="SalesManager", status=404)
        self.call("POST", "/picked", {**pick, "line": 1}, status=400)
        lead = self.call("POST", "/picked", pick)["id"]
        got = self.one(lead)
        self.assertEqual((got["source_title"], got["source_url"], got["by_ai"], got["found_on"]), ("chitra.example", "", True, job["created_at"][:10]))
        self.call("POST", f"/one/{lead}/research")
        self.wait(lambda: self.one(lead)["research"])
        self.assertIsNone(self.leads.get_lead(*self.ctx, lead, self.app.auth.get_user(self.tid, self.checker))["research"])
        self.ai.result = {"why": [], "offer": "x", "questions": [], "objections": [], "message_en": "a", "message_hi": "b"}
        self.call("POST", f"/one/{lead}/advice")
        self.wait(lambda: self.one(lead)["advice"])
        self.assertNotIn("packs snacks", self.ai.sent[-1][1])  # Google's results go into no other request

    # ── Near the factory ──────────────────────────────────────────────────
    HOME = {"name": "Chakan, Pune", "lat": 18.76, "lon": 73.86}

    def around(self, *names: Any, **form: Any) -> Dict[str, Any]:
        """Each name 1.1 km further north."""
        elements = [{"type": "node", "id": i, "lat": 18.76 + 0.01 * i, "lon": 73.86, "tags": n if isinstance(n, dict) else {"name": n, "man_made": "works"}} for i, n in enumerate(names, 1)]
        with mock.patch.object(nearby, "read_place", return_value=self.HOME) as place, mock.patch.object(nearby, "read_map", return_value=elements) as asked:
            self.call("POST", "/nearby", {"where": "Chakan, Pune", "km": "10", "kinds": ["factories", "offices"], **form})
            job = self.wait(lambda: self.call("GET", "/nearby")["search"])
        self.places, self.query = place.call_count, asked.call_args and asked.call_args[0][0]
        return {**self.call("GET", "/nearby"), "search": job}

    def test_businesses_near_you_are_added_together(self) -> None:
        self.new("Asha Plastics Pvt Ltd")
        got = self.around({"name": "Beta Foods", "office": "company", "product": "pickles", "phone": "+91 20 1234 5678; +91 98", "website": "beta.example", "addr:city": "Pune"}, "ASHA PLASTICS", "Chakan MIDC", "Delta Works", "Delta Works Ltd", {"man_made": "works"}, item_id=self.fg)
        self.assertEqual([(b["name"], b["km"]) for b in got["found"]], [("Beta Foods", 1.1), ("Delta Works", 4.4)])
        self.assertEqual((got["search"]["result"]["found"], got["search"]["result"]["known"]), (2, 1))
        self.assertIn('nwr["office"="company"][name];', self.query)
        beta, delta = (b["id"] for b in got["found"])
        self.call("POST", "/nearby/decide", {"ids": [beta], "add": True}, who="Viewer", status=403)
        self.call("POST", "/nearby/decide", {"ids": []}, status=400)
        self.assertEqual(self.call("POST", "/nearby/decide", {"ids": [beta], "add": True}), {"added": 1, "had": 0})
        self.assertEqual(self.call("POST", "/nearby/decide", {"ids": [beta], "add": True})["added"], 0)
        lead = next(r for r in self.leads.list_leads(*self.ctx) if r["title"] == "Beta Foods")
        self.assertEqual((lead["km"], lead["km_from"], lead["phone"], lead["website"], lead["city"], lead["item_id"], lead["by_ai"]), ("1.1", "Chakan, Pune", "+91 20 1234 5678", "https://beta.example", "Pune", self.fg, False))
        self.assertEqual(lead["reason"], "Company: pickles, 1.1 km from Chakan, Pune in a straight line.")
        self.call("POST", "/nearby/decide", {"ids": [delta]})
        again = self.around("Beta Foods", "Delta Works", "Epsilon Castings")  # decided ones don't come back, and the place is known
        self.assertEqual(([b["name"] for b in again["found"]], self.places), (["Epsilon Castings"], 0))

    def test_what_the_map_search_refuses(self) -> None:
        for wrong in ({"kinds": []}, {"kinds": ["nonsense"]}, {"km": 500}, {"where": ""}, {"kinds": list(nearby.KINDS)}):
            self.call("POST", "/nearby", {"where": "Chakan, Pune", "km": "10", "kinds": ["offices"], **wrong}, status=400)
        with mock.patch.object(nearby, "read_place", return_value=None):
            self.call("POST", "/nearby", {"where": "Nowhereville", "km": "10", "kinds": ["offices"]})
            self.assertIn("was not found", self.wait(lambda: self.call("GET", "/nearby")["search"])["error"])
        with mock.patch.dict("os.environ", {"LEADS_MAP_URL": ""}):
            self.assertFalse(self.call("GET", "/nearby")["on"])
            self.call("POST", "/nearby", {"where": "Chakan, Pune", "km": "10", "kinds": ["offices"]}, status=400)
        self.assertAlmostEqual(nearby.km_between(18.5204, 73.8567, 19.0760, 72.8777), 120, delta=1)  # Pune to Mumbai

    def test_a_busy_map_server_is_asked_again(self) -> None:
        busy = nearby.urllib.error.HTTPError("u", 504, "busy", {}, None)  # type: ignore[arg-type]
        with mock.patch.object(nearby.time, "sleep"), mock.patch.object(nearby, "_fetch", side_effect=[busy, {"elements": [1]}]):
            self.assertEqual(nearby.read_map("q"), [1])
        with mock.patch.object(nearby.time, "sleep"), mock.patch.object(nearby, "_fetch", side_effect=busy) as asked:
            self.assertRaisesRegex(ValueError, "busy", nearby.read_map, "q")
        self.assertEqual(asked.call_count, 6)

    def test_contact_from_their_website(self) -> None:
        pages = {"https://beta.example": '<script>x@y.in</script><a href="/contact-us">Contact</a> Rahul: rahul@beta.example', "https://beta.example/contact-us": '<a href="tel:+91%2020%202712%203456">Call</a> sales@beta.example'}

        def get(url: str) -> Any:
            if url not in pages:
                raise OSError("404")
            return url, pages[url]

        lead = self.new("Beta Foods", website="https://beta.example")
        with mock.patch.object(contact_page, "get", get):
            self.assertEqual(self.call("POST", f"/one/{lead}/site"), {"phone": "+91 20 2712 3456", "email": "sales@beta.example", "page": "https://beta.example/contact-us"})
            self.assertEqual(self.one(lead)["phone"], "")  # a person saves it
            pages["https://beta.example/robots.txt"] = "User-agent: *\nDisallow: /"
            self.assertIn("asks programs not to", self.call("POST", f"/one/{lead}/site", status=400)["error"])
        self.call("POST", f"/one/{self.new('No Site')}/site", status=400)
        for inside in ("http://127.0.0.1/", "http://169.254.169.254/latest", "http://localhost/", "http://10.0.0.1/", "http://[::1]/", "https://example.com:8443/", "file:///etc/passwd"):
            self.assertRaises(OSError, contact_page.get, inside)

    def test_only_the_business_goes_to_the_web_and_no_contact_to_the_advice(self) -> None:
        lead = self.leads.create(*self.ctx, {"company_name": "Asha Plastics", "name": "R. Kadam", "phone": "9820011223", "email": "r@asha.in", "city": "Pune", "need": "Ask R on 98200 11223 about boxes", "qty": 1500, "needed_by": ago(-9)}, self.maker)["id"]
        self.ai.result = {"sources": [], "cut_short": False, "findings": [page("It makes pipes")]}
        self.call("POST", f"/one/{lead}/research")
        self.assertEqual(self.wait(lambda: self.one(lead)["research"])["result"]["findings"][0]["text"], "It makes pipes")
        self.ai.result = {"why": ["Probably packs"], "offer": "A sample at ₹777", "questions": ["How much?"], "objections": [{"they_say": "No", "you_say": "Why?"}], "message_en": "Hello, this is [NAME]", "message_hi": "नमस्ते"}
        self.call("POST", f"/one/{lead}/advice")
        advice = self.wait(lambda: self.one(lead)["advice"])
        self.assertEqual((advice["result"]["unknown"], advice["result"]["with_research"]), (["₹777"], True))
        self.assertEqual(self.ai.sent[0], ("research_lead", "Asha Plastics, Pune"))
        self.assertEqual(advice["result"]["message_en"], "Hello, this is Maker")
        self.assertIn('"quantity": "1500", "needed_by": "' + ago(-9), self.ai.sent[1][1])
        for private in ("Maker", "11223", "r@asha.in", "Kadam", "selling_price"):
            self.assertNotIn(private, self.ai.sent[1][1])
        person = self.leads.create(*self.ctx, {"name": "Only A Person"}, self.maker)["id"]
        self.call("POST", f"/one/{person}/research", status=400)

    def test_a_pasted_enquiry_fills_the_form_and_ideas_name_your_products(self) -> None:
        self.ai.result = {"business": "Bela Foods", "contact": "S. Iyer", "town": "Surat", "state": "Gujarat", "website": "", "product": "FG", "their_words": "box tape", "quantity": "approx 1,200 rolls of 48mm", "needed_by": "next week", "need": "Closing boxes"}
        job = self.call("POST", "/read", {"text": "We need 1,200 rolls for closing boxes. S. Iyer, 98200 11223, iyer@bela.in"})["id"]
        got = self.wait(lambda: self.call("GET", f"/jobs/{job}"))["result"]
        self.assertEqual((got["item_id"], got["qty"], got["state_code"], got["needed_by"], got["phone"], got["email"]), (self.fg, "1200", "24", "", "9820011223", "iyer@bela.in"))
        self.assertNotIn("11223", self.ai.sent[0][1])
        self.assertNotIn("iyer@", self.ai.sent[0][1])
        self.assertEqual(self.leads.list_leads(*self.ctx), [])
        self.call("GET", f"/jobs/{job}", who="Viewer", status=404)
        self.ai.result = {"kinds": [{"kind": "Packers", "product": "FG", "why": "x", "search": "packers", "nearby": ["Factories and works", "Made up"]}, {"kind": "Y", "product": "Invented", "why": "x", "search": "y"}]}
        self.call("POST", "/ideas", {"where": "Pune"})
        self.assertEqual([(k["kind"], k["nearby"]) for k in self.wait(lambda: self.leads.found(*self.ctx, self.maker)["ideas"])["result"]["kinds"]], [("Packers", ["factories"])])

    def test_a_quantity_is_read_only_when_there_is_one(self) -> None:
        said = {"approx 1,500 rolls": "1500", "1500 rolls of 48mm x 65": "", "48 mm": "", "500 to 600": "", "1.5 lakh": "", "2.5 kg": "2.5", "1,500 rolls, 1500 a month": "1500", "": ""}
        self.assertEqual({k: one_quantity(k) for k in said}, said)

    def test_without_ai_everything_else_works_and_failures_are_told(self) -> None:
        self.ai.off = "AI isn't connected yet."
        lead = self.new()
        self.assertEqual(self.one(lead)["ai"], {"web": self.ai.off, "advice": self.ai.off})
        self.call("POST", "/found", {"what": "tape", "where": "Pune", "who_buys": "exporters"}, status=400)
        self.ai.off, self.ai.result = "", ValueError("The limit is reached")
        self.call("POST", "/found", {"what": "tape", "where": "Pune", "who_buys": "exporters"})
        self.assertEqual(self.wait(lambda: self.leads.found(*self.ctx, self.maker)["search"])["error"], "The limit is reached")
        del self.app.services["ai"]
        self.assertEqual(self.one(lead)["ai"]["web"], "AI is not installed.")

    # ── Won and lost ───────────────────────────────────────────────────────
    def test_the_sums(self) -> None:
        low, high = engines.likely_range(5, 10)
        self.assertAlmostEqual(low, 0.2693, 3)   # Wilson, 90%, worked out by hand
        self.assertAlmostEqual(high, 0.7307, 3)
        self.assertAlmostEqual(engines.by_chance(3, 4, 1, 4), 34 / 70)  # the lady tasting tea
        self.assertAlmostEqual(engines.by_chance(8, 10, 2, 10), 2 * (45 * 45 + 10 * 10 + 1) / 184756)
        self.assertEqual([engines._indian(v) for v in (999, 1000, 123456, 12345678)], ["999", "1,000", "1,23,456", "1,23,45,678"])
        self.assertEqual([engines.reason_key(w) for w in ("Too costly", "Delivery too late", "", "Moved away")], ["price", "delivery", "unsaid", "moved away"])

    def closed(self, n: int, won: int, days: int, source: str) -> None:
        for i in range(n):
            lead = self.leads.create(*self.ctx, {"company_name": f"{source}{days}{i}", "source": source, "received_on": ago(40), "estimated_value": 1000, "anyway": True}, self.maker)["id"]
            self.leads.add_contact(*self.ctx, lead, {"kind": "call", "outcome": "reached", "happened_on": ago(40 - days)}, self.maker)
            if i < won:
                self.leads.update(*self.ctx, lead, {"need": "Boxes"}, self.maker)
                self.sales.update_opportunity(*self.ctx, self.leads.convert(*self.ctx, lead, self.maker)["deal_id"], {"stage": "won"})
            else:
                self.leads.close(*self.ctx, lead, "Price too high", self.maker)

    def test_the_dashboard_says_what_wins_and_when_it_cannot_tell(self) -> None:
        self.closed(9, 5, 0, "referral")
        r = self.leads.results(*self.ctx)
        self.assertEqual((r["total"]["won"], r["total"]["lost"], r["total"]["enough"], r["likely_value"], r["total"]["won_value"]), (5, 4, False, None, 5000))
        self.assertEqual({g["verdict"] for part in r["groups"] for g in part["rows"]}, {"few"})
        self.assertEqual([i["title"] for i in r["improve"]], ["Most is lost over: price"])
        self.closed(6, 5, 1, "referral")
        self.closed(15, 1, 6, "campaign")
        r = self.leads.results(*self.ctx)
        sources = {g["name"]: g for g in next(p["rows"] for p in r["groups"] if p["key"] == "source")}
        self.assertEqual((sources["Someone referred them"]["verdict"], sources["Advert or fair"]["verdict"]), ("better", "worse"))
        sooner = next(i for i in r["improve"] if i["title"] == "Answer sooner")
        self.assertIn("You won 67% of the 15 leads you spoke to within a day, and 7% of the 15", sooner["evidence"])
        self.assertAlmostEqual(sooner["worth"], (10 / 15 - 1 / 15) * 15 * 1000)
        self.assertEqual((r["came"], r["total"]["closed"], sum(m["won"] + m["lost"] for m in r["months"]), r["path"][-1]), (30, 30, 30, ["Won", 11]))
        self.assertEqual(self.leads.results(*self.ctx, ago(400), ago(380))["total"]["closed"], 0)
        plan = self.one(self.new())["plan"]
        self.assertTrue(any("you lost 19 of 19 leads over this" in h for s in plan if s["key"] == "quote" for h in s["how"]))

    def test_luck_is_not_called_a_difference(self) -> None:
        self.closed(12, 7, 0, "web")
        self.closed(12, 5, 5, "portal")
        r = self.leads.results(*self.ctx)
        self.assertEqual({g["verdict"] for g in next(p["rows"] for p in r["groups"] if p["key"] == "source")}, {"same"})
        self.assertNotIn("Answer sooner", [i["title"] for i in r["improve"]])

    # ── Who may do what ────────────────────────────────────────────────────
    def test_roles_companies_and_bad_input(self) -> None:
        lead = self.new()
        self.call("GET", "/list", who="WarehouseManager")
        self.call("POST", "/list", {"company_name": "X"}, who="WarehouseManager", status=403)
        self.call("POST", "/list", {"company_name": "X"}, who="SalesManager")
        other = self.app.tenancy.create_company(self.tid, "C2", "Second")["id"]
        self.assertEqual(self.leads.list_leads(self.tid, other), [])
        with self.assertRaises(KeyError):
            self.leads.update(self.tid, other, lead, {"city": "x"}, self.maker)
        for bad in ({"source": "magic"}, {"state_code": "99"}, {"website": "javascript:alert(1)"}, {"is_sample": 1}, {"qty": -1}, {"needed_by": "soon"}, {"item_id": "nope"}):
            self.assertRaises((ValueError, KeyError), self.leads.update, *self.ctx, lead, bad, self.maker)
        self.call("POST", "/list", {"company_name": "Y", "by_ai": 1}, status=400)
        self.call("GET", "/results", query={"start": "x"}, status=400)
