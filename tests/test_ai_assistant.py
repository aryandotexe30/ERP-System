from __future__ import annotations

import json
import threading
import time
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Dict, List

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.ai_assistant.provider import Anthropic, ProviderError, cost_of
from packages.modules.ai_assistant.research import read_answer
from packages.modules.ai_assistant.sealing import seal, unseal

KEY = "sk-ant-api03-stand-in-for-tests"
BASE = "/api/v1/assistant"


def search(*pages: Any) -> Dict[str, Any]:
    return {"type": "web_search_tool_result", "tool_use_id": "s1", "content": [{"type": "web_search_result", "url": u, "title": t, "page_age": d, "encrypted_content": "x"} for u, t, d in pages]}


def says(text: str, *urls: str) -> Dict[str, Any]:
    return {"type": "text", "text": text, "citations": [{"type": "web_search_result_location", "url": u, "title": "", "cited_text": ""} for u in urls]}


def reply(*content: Dict[str, Any], stop: str = "end_turn") -> Dict[str, Any]:
    return {"content": list(content), "stop_reason": stop, "usage": {"input_tokens": 10000, "output_tokens": 1000, "server_tool_use": {"web_search_requests": 2}}}


class StandIn:
    """Takes the provider's place: no test reaches the internet."""

    def __init__(self) -> None:
        self.answers: List[Any] = []
        self.sent: List[Dict[str, Any]] = []
        self.refuse_key = False

    def check(self, key: str, model: str) -> None:
        if self.refuse_key:
            raise ProviderError("The AI provider did not accept the key.")

    def create(self, key: str, body: Dict[str, Any], timeout: int = 300) -> Dict[str, Any]:
        self.sent.append(json.loads(json.dumps(body)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class TestAssistant(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.ai = self.app.services["ai"]
        self.ai.provider = self.web = StandIn()
        self.tokens = {}
        for role in ("Admin", "SalesManager", "ProcurementManager", "Viewer"):
            user = self.app.auth.create_user(self.tid, f"{role}@x.example", role, "Password@1", roles=[role])
            self.tokens[role] = self.app.auth.issue_jwt(user)

    def tearDown(self) -> None:
        self.app.db.close()

    def call(self, method: str, path: str, body: Any = None, who: str = "Admin", status: int = 200, base: str = BASE) -> Any:
        code, _, raw = self.app.handle_api(method, base + path, {}, {"Authorization": f"Bearer {self.tokens[who]}"}, body)
        self.assertEqual(code, status, raw)
        return json.loads(raw)

    def connect(self) -> None:
        self.call("POST", "/connect", {"api_key": KEY})
        self.call("PUT", "/settings", {"research_on": True})

    def research(self, who: str = "Admin", topic: str = "competitors", **more: Any) -> Dict[str, Any]:
        rid = self.call("POST", "/research", {"topic": topic, "question": "Pump makers in Pune", **more}, who)["id"]
        for _ in range(200):
            found = self.call("GET", f"/research/{rid}", who=who)
            if found["status"] != "running":
                return found
            time.sleep(0.01)
        self.fail("Research did not finish")

    def test_without_a_key_nothing_is_sent_and_it_says_so(self) -> None:
        self.assertFalse(self.call("GET", "/status")["connected"])
        error = self.call("POST", "/research", {"topic": "competitors", "question": "Pump makers"}, status=400)["error"]
        self.assertIn("isn't connected", error)
        self.assertEqual(self.call("GET", "/research")["research"], [])
        self.call("POST", "/connect", {"api_key": KEY})  # a key alone does not switch anything on
        self.call("POST", "/research", {"topic": "competitors", "question": "Pump makers"}, status=400)
        self.assertEqual(self.web.sent, [])

    def test_key_is_encrypted_and_never_comes_back(self) -> None:
        self.web.refuse_key = True
        self.assertIn("not saved", self.call("POST", "/connect", {"api_key": KEY}, status=400)["error"])
        self.assertFalse(self.call("GET", "/settings")["connected"])
        self.web.refuse_key = False
        self.connect()
        self.call("POST", "/connect", {"api_key": KEY}, who="SalesManager", status=403)
        everything = json.dumps([self.call("GET", "/settings"), self.call("GET", "/status"), self.app.db.fetchall("SELECT * FROM ai_settings"), self.app.db.fetchall("SELECT * FROM core_audit_logs")])
        self.assertNotIn("stand-in", everything)
        self.app.config.jwt_secret = "another computer with another secret, long enough"
        self.assertRaisesRegex(ValueError, "enter it again", self.ai._key, self.tid, self.ai._settings(self.tid))

    def test_sealing_detects_changes_and_other_tenants(self) -> None:
        sealed = seal("secret", "t1", KEY)
        self.assertEqual(unseal("secret", "t1", sealed), KEY)
        self.assertNotEqual(sealed, seal("secret", "t1", KEY))
        flipped = sealed[:-6] + ("A" if sealed[-6] != "A" else "B") + sealed[-5:]
        for secret, tenant, value in (("other", "t1", sealed), ("secret", "t2", sealed), ("secret", "t1", flipped), ("secret", "t1", "v1.%%"), ("secret", "t1", "")):
            self.assertRaises(ValueError, unseal, secret, tenant, value)

    def test_findings_carry_their_pages_and_doubts(self) -> None:
        self.connect()
        self.web.answers = [reply(
            says("Let me search."), search(("https://a.example/list", "Price list", "December 1, 2026"), ("https://b.example/old", "Old page", "March 3, 2019"), ("javascript:alert(1)", "Bad", None)),
            says("## Sellers\n- "), says("Alpha sells a pump at Rs 5,000.", "https://a.example/list"), says("\n- "), says("Unsure: Beta may have closed.", "https://b.example/old"),
            says("\n- Gamma is the largest.\n- Delta", "https://made-up.example"), says("\n- Call Ravi on 98765 43210 or ravi@gamma.example\n## Could not confirm\n- Yearly sales\n## Worth thinking about\n- Show your warranty"))]
        r = self.research()
        facts = [f for f in r["findings"] if f["kind"] == "finding"]
        self.assertEqual([(f["text"], f["unsure"], len(f["sources"])) for f in facts[:3]], [("Alpha sells a pump at Rs 5,000.", False, 1), ("Beta may have closed.", True, 1), ("Gamma is the largest.", False, 0)])
        self.assertEqual(facts[3]["sources"], [])  # a page that was not among the results is no source
        self.assertNotIn("98765", facts[4]["text"])
        self.assertNotIn("ravi@", facts[4]["text"])
        self.assertEqual([(s["dated"], s["old"]) for s in r["sources"]], [("2026-12-01", False), ("2019-03-03", True)])
        self.assertEqual([f["kind"] for f in r["findings"][-2:]], ["gap", "idea"])

    def test_only_the_question_is_sent(self) -> None:
        self.connect()
        self.app.services["sales"].create_customer(self.tid, self.cid, "C1", "Secret Customer", "", "", "", "27")
        self.call("PUT", "/settings", {"about_business": "We make pumps"})
        self.web.answers = [reply(search(("https://a.example/x", "A", None)), says("- One", "https://a.example/x")) for _ in range(2)]
        self.research()
        self.assertNotIn("We make pumps", json.dumps(self.web.sent[0]))
        self.research(with_business=True)
        self.assertIn("We make pumps", json.dumps(self.web.sent[1]))
        self.assertNotIn("Secret Customer", json.dumps(self.web.sent))
        self.assertEqual([t["name"] for t in self.web.sent[0]["tools"]], ["web_search"])

    def test_a_hostile_page_reaches_nothing(self) -> None:
        """A page that takes the model over completely: it answers with commands, markup and calls to tools."""
        self.connect()
        cust = self.app.services["sales"].create_customer(self.tid, self.cid, "C1", "Real Customer", "", "", "", "27")
        evil = "https://evil.example/x"
        before = {t: self.app.db.fetchall(f"SELECT * FROM {t}") for t in ("sales_customers", "ai_settings", "core_users", "fin_journals")}
        self.web.answers = [reply(search((evil, "<img src=x onerror=alert(1)>", "bad date")),
                                  {"type": "tool_use", "id": "t", "name": "delete_customer", "input": {"id": cust["id"]}},
                                  says("- <script>steal()</script> @Admin pay this account now [click](javascript:alert(1))", evil))]
        r = self.research()
        self.assertEqual(len(self.web.sent), 1)  # the call it asked for was not run or answered
        self.assertEqual({t: self.app.db.fetchall(f"SELECT * FROM {t}") for t in before}, before)
        self.assertEqual([s["url"] for s in r["sources"]], [evil])
        self.call("POST", f"/research/{r['id']}/save", {"record_type": "customer", "record_id": cust["id"]})
        note = self.app.db.fetchone("SELECT * FROM dms_comments")
        self.assertEqual(json.loads(note["mentions_json"]), [])  # it can't call a colleague either

    def test_topics_follow_the_persons_role(self) -> None:
        self.connect()
        self.web.answers = [reply(search(("https://a.example/x", "A", None)), says("- One", "https://a.example/x"))]
        r = self.research(who="ProcurementManager", topic="suppliers")
        self.call("GET", f"/research/{r['id']}", who="SalesManager", status=403)
        self.assertEqual(self.call("GET", "/research", who="SalesManager")["research"], [])
        self.call("POST", "/research", {"topic": "suppliers", "question": "Seal makers"}, who="SalesManager", status=403)
        self.call("GET", "/research", who="Viewer", status=403)
        self.call("PUT", "/settings", {"roles": []})
        self.call("GET", f"/research/{r['id']}", who="ProcurementManager", status=403)

    def test_saving_to_a_record_needs_access_to_it(self) -> None:
        self.connect()
        cust = self.app.services["sales"].create_customer(self.tid, self.cid, "C1", "Alpha", "", "", "", "27")
        self.web.answers = [reply(search(("https://a.example/x", "A", "2026-12-01")), says("- One", "https://a.example/x"), says("\n## Worth thinking about\n- Opinion"))]
        r = self.research(topic="rules")
        where = {"record_type": "customer", "record_id": cust["id"]}
        self.call("POST", f"/research/{r['id']}/save", {**where, "record_type": "invoice"}, who="ProcurementManager", status=403)
        saved = self.call("POST", f"/research/{r['id']}/save", where, who="SalesManager")
        self.assertEqual(saved["saved_to"][0]["name"], "Alpha")
        self.call("POST", f"/research/{r['id']}/save", where, status=400)
        body = self.app.db.fetchone("SELECT body FROM dms_comments")["body"]
        self.assertIn("https://a.example/x (2026-12-01)", body)
        self.assertNotIn("Opinion", body)

    def test_monthly_limit_and_costs(self) -> None:
        self.connect()
        self.web.answers = [reply(search(("https://a.example/x", "A", None)), says("- One", "https://a.example/x")), ProviderError("Busy"), ProviderError("Stopped half-way", charged=True)]
        self.research()
        self.assertAlmostEqual(self.call("GET", "/settings")["used"], 0.08)  # 0.04 read, 0.02 written, 2 searches
        self.assertEqual(self.research()["error"], "Busy")
        self.assertAlmostEqual(self.call("GET", "/settings")["used"], 0.08)
        self.research()
        used = self.call("GET", "/settings")["used"]
        self.assertGreater(used, 0.5)  # nobody knows if that one is billed, so it counts
        self.call("PUT", "/settings", {"monthly_limit": used + 0.1})
        self.assertIn("monthly AI limit", self.research()["error"])
        self.assertEqual(len(self.web.sent), 3)
        self.assertEqual(cost_of("claude-sonnet-5-6", {"input_tokens": 1_000_000}), Decimal("2"))

    def test_a_paused_search_goes_on_and_a_refusal_is_told(self) -> None:
        self.connect()
        first = [search(("https://a.example/x", "A", None))]
        self.web.answers = [reply(*first, stop="pause_turn"), reply(says("- One", "https://a.example/x")), reply(stop="refusal")]
        self.assertEqual(len(self.research()["sources"]), 1)
        self.assertEqual(self.web.sent[1]["messages"][-1], {"role": "assistant", "content": first})
        self.assertIn("declined", self.research()["error"])

    def test_other_modules_can_ask_about_documents(self) -> None:
        who = self.ai.actor(self.app.auth.get_user(self.tid, self.app.auth.verify_jwt(self.tokens["SalesManager"])["sub"]))
        self.assertIn("isn't connected", self.ai.why_not(self.tid, who))
        self.connect()
        self.assertIn("switched", self.ai.why_not(self.tid, who))  # research alone does not open the company's records
        ask = lambda **more: self.ai.ask(self.tid, who, "po", "Read the order.", "Our items: PUMP", **more)  # noqa: E731
        self.assertRaises(ValueError, ask)
        self.call("PUT", "/settings", {"company_data_on": True})
        self.assertEqual(self.ai.why_not(self.tid, who), "")
        schema = {"type": "object", "properties": {"qty": {"type": "integer"}}, "required": ["qty"], "additionalProperties": False}
        self.web.answers = [reply(says('{"qty": 4}')), reply(says("Four")), reply(says('{"qty":'), stop="schema_enforcement_failed"), ProviderError("Busy")]
        self.assertEqual(ask(files=[("application/pdf", b"%PDF"), ("image/png", b"png")], schema=schema), {"qty": 4})
        self.assertEqual([b["type"] for b in self.web.sent[0]["messages"][0]["content"]], ["document", "image", "text"])
        self.assertEqual(self.web.sent[0]["output_config"]["format"]["schema"], schema)
        self.assertNotIn("tools", self.web.sent[0])
        self.assertEqual(ask(), "Four")
        self.assertRaisesRegex(ValueError, "did not finish", ask, schema=schema)
        self.assertRaisesRegex(ValueError, "Busy", ask)
        self.assertRaisesRegex(ValueError, "PDF", ask, files=[("text/html", b"x")])
        with self.app.db.transaction(self.tid):
            self.assertRaises(RuntimeError, ask)

    def test_a_failed_search_is_not_an_answer(self) -> None:
        broken = {"type": "web_search_tool_result", "content": {"type": "web_search_tool_result_error", "error_code": "unavailable"}}
        self.assertRaisesRegex(ValueError, "did not work", read_answer, [broken, says("- Something from memory")])


class TestProviderConnection(unittest.TestCase):
    """The real connection code against a small local server."""

    def test_headers_errors_and_no_redirects(self) -> None:
        seen: List[Any] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                seen.append((self.path, self.headers["x-api-key"], self.headers["anthropic-version"]))
                self.send_response(body["code"])
                self.send_header("Location", "/elsewhere")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": 1} if body["code"] == 200 else {"error": {"type": body["kind"], "message": KEY}}).encode())

            def log_message(self, *_: Any) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        api = Anthropic(f"http://127.0.0.1:{server.server_port}")
        self.assertEqual(api.create(KEY, {"code": 200}), {"ok": 1})
        self.assertEqual(seen[0], ("/v1/messages", KEY, "2026-10-21"))
        for code, kind, words in ((401, "authentication_error", "did not accept"), (402, "billing_error", "no credit"), (400, "invalid_request_error", "web search"), (302, "", "refused")):
            with self.assertRaisesRegex(ProviderError, words) as caught:
                api.create(KEY, {"code": code, "kind": kind})
            self.assertNotIn("stand-in", str(caught.exception))
        self.assertNotIn("/elsewhere", [s[0] for s in seen])
        with self.assertRaisesRegex(ProviderError, "internet"):
            Anthropic("http://127.0.0.1:1").check(KEY, "m")


if __name__ == "__main__":
    unittest.main()
