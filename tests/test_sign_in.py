from __future__ import annotations

import base64
import http.client
import json
import os
import re
import ssl
import tempfile
import threading
import time
import unittest
from typing import Any, Dict, Optional
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from apps.api.app import ERPApplication
from apps.api.server import create_server
from packages.core import auth
from packages.core.config import AppConfig
from packages.core.https_certificate import ensure_certificate

EMAIL, PASSWORD = "asha@example.in", "Monsoon-Rain-7"
CLIENT_ID = "1234-abc.apps.googleusercontent.com"
PAGE = {"X-TarasAI-App": "1", "Host": "localhost:8092"}


class SignInCase(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.app.tenancy.ensure_default_company(self.tid)
        self.user = self.app.auth.create_user(self.tid, EMAIL, "Asha Rao", PASSWORD, roles=["Admin"])
        self.jar: Dict[str, str] = {}

    def tearDown(self) -> None:
        self.app.db.close()

    def call(self, method: str, path: str, body: Any = None, headers: Optional[Dict[str, str]] = None) -> tuple:
        """Like a browser: sends the cookies it was given, and keeps new ones."""
        parts = urlsplit(path)
        sent = {**(PAGE if headers is None else headers), "Cookie": "; ".join(f"{k}={v}" for k, v in self.jar.items())}
        status, out, raw = self.app.handle_api(method, parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}, sent, body, "127.0.0.1")
        self.cookies = out.get("Set-Cookie", [])
        for cookie in self.cookies:
            name, _, value = cookie.split(";")[0].partition("=")
            self.jar.pop(name, None)
            if value:
                self.jar[name] = value
        return status, json.loads(raw) if raw else out["Location"]

    def sign_in(self, password: str = PASSWORD) -> tuple:
        return self.call("POST", "/api/v1/auth/login", {"email": EMAIL, "password": password})

    def opens(self, headers: Optional[Dict[str, str]] = None) -> int:
        return self.call("GET", "/api/v1/core/bootstrap", headers=headers)[0]


class TestSessions(SignInCase):
    def test_pages_get_a_cookie_and_programs_a_token(self) -> None:
        status, body = self.sign_in()
        self.assertEqual((status, "access_token" in body), (200, False))
        self.assertRegex(self.cookies[0], r"; HttpOnly; SameSite=Strict$")
        self.assertEqual(self.opens(), 200)
        self.assertEqual(self.opens({"Host": "localhost:8092"}), 401)  # a cookie alone, as another site would send it
        self.call("POST", "/api/v1/auth/login", {"email": EMAIL, "password": PASSWORD}, {**PAGE, "X-ERP-HTTPS": "1"})
        self.assertTrue(self.cookies[0].endswith("; Secure"))
        token = self.call("POST", "/api/v1/auth/login", {"email": EMAIL, "password": PASSWORD}, {})[1]["access_token"]
        self.jar.clear()
        self.assertEqual((self.cookies, self.opens({"Authorization": f"Bearer {token}"})), ([], 200))

    def test_signing_out_ends_the_session_itself(self) -> None:
        self.sign_in()
        stolen = dict(self.jar)
        self.assertEqual(self.call("POST", "/api/v1/auth/sign-out")[0], 200)
        self.assertEqual(self.jar, {})
        self.jar = stolen
        self.assertEqual(self.opens(), 401)
        phone = self.sign_in() and dict(self.jar)
        self.sign_in()
        self.call("POST", "/api/v1/auth/sign-out", {"everywhere": True})
        self.jar = phone
        self.assertEqual(self.opens(), 401)

    def test_new_password_keeps_this_device_and_ends_the_rest(self) -> None:
        phone = self.sign_in() and dict(self.jar)
        self.sign_in()
        for weak in ("short", "aaaaaaaaa", "12345678", "Password123", EMAIL):
            self.assertEqual(self.call("POST", "/api/v1/auth/change-password", {"old_password": PASSWORD, "new_password": weak})[0], 400, weak)
        status, body = self.call("POST", "/api/v1/auth/change-password", {"old_password": PASSWORD, "new_password": "Harvest-Moon-9"})
        self.assertEqual((status, "access_token" in body, self.opens()), (200, False, 200))
        self.jar = phone
        self.assertEqual(self.opens(), 401)

    def test_a_switched_off_person_is_out_at_once(self) -> None:
        self.sign_in()
        self.app.db.execute("UPDATE core_users SET is_active = 0 WHERE id = ?", (self.user["id"],))
        self.assertEqual(self.opens(), 401)

    def test_people_from_before_the_update_still_get_in(self) -> None:
        old_hash = "pbkdf2_sha256$5a17$" + auth._derive(PASSWORD, "5a17", 120_000)
        self.app.db.execute("UPDATE core_users SET password_hash = ? WHERE id = ?", (old_hash, self.user["id"]))
        old_token = self.app.auth.issue_jwt(self.user)
        self.assertEqual(self.call("POST", "/api/v1/auth/session", {}, {**PAGE, "Authorization": f"Bearer {old_token}"})[0], 200)
        self.assertEqual(self.opens(), 200)
        self.assertEqual((self.sign_in("wrong one")[0], self.sign_in()[0]), (401, 200))
        with mock.patch.object(auth, "PASSWORD_ROUNDS", 130_000):
            self.assertEqual(self.sign_in()[0], 200)
            stored = self.app.db.fetchone("SELECT password_hash FROM core_users WHERE id = ?", (self.user["id"],))["password_hash"]
            self.assertTrue(stored.startswith("pbkdf2_sha256$130000$"))
            self.assertEqual(self.sign_in()[0], 200)


class TestGoogle(SignInCase):
    """Google is played by a stand-in that checks what the real one would."""

    def setUp(self) -> None:
        super().setUp()
        self.claims: Dict[str, Any] = {"email": "Asha@Example.in", "email_verified": True, "sub": "1001"}
        self.app.google.exchange = self.stand_in
        self.app.google.save(self.tid, CLIENT_ID, "right", "http://localhost:8092/api/v1/auth/google/return")

    def stand_in(self, fields: Dict[str, str]) -> Dict[str, Any]:
        if fields["client_secret"] != "right":
            return {"error": "invalid_client"}
        if fields["code"] != "good":
            return {"error": "invalid_grant"}
        sent = self.asked
        challenge = base64.urlsafe_b64encode(auth.hashlib.sha256(fields["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        self.assertEqual((challenge, fields["redirect_uri"]), (sent["code_challenge"], sent["redirect_uri"]))
        claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "exp": time.time() + 3000, "nonce": sent["nonce"], **self.claims}
        return {"id_token": f"h.{base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b'=').decode()}.s"}

    def go(self, code: str = "good", state: str = "") -> str:
        status, body = self.call("POST", "/api/v1/auth/google/start", {})
        self.assertEqual(status, 200)
        self.asked = {k: v[0] for k, v in parse_qs(urlsplit(body["url"]).query).items()}
        # Google sends the browser back without our header
        status, where = self.call("GET", f"/api/v1/auth/google/return?code={code}&state={state or self.asked['state']}", headers={"Host": "localhost:8092"})
        self.assertEqual((status, "erp_google" in self.jar), (302, False))
        return where

    def test_a_known_person_gets_in(self) -> None:
        self.assertEqual(self.go(), "/?google=ok")
        self.assertEqual(self.opens(), 200)
        self.assertEqual(self.asked["redirect_uri"], "http://localhost:8092/api/v1/auth/google/return")
        self.assertEqual(self.sign_in()[0], 200)  # the password still works

    def test_everyone_else_is_refused(self) -> None:
        def refused(**claims: Any) -> str:
            before, self.claims = self.claims, {**self.claims, **claims}
            where, self.claims = self.go(), before
            self.assertEqual(self.opens(), 401)
            return re.sub(r".*google=(\w+)#sign-in", r"\1", where)

        self.assertEqual(refused(email="stranger@example.in"), "no_user")
        self.assertEqual(refused(email_verified=False), "not_verified")
        self.assertEqual(refused(email_verified="true"), "not_verified")
        for wrong in ({"aud": "someone-else"}, {"iss": "https://evil.example"}, {"exp": 1}, {"nonce": "old"}, {"sub": ""}):
            self.assertEqual(refused(**wrong), "failed", wrong)
        self.assertEqual(len(self.app.auth.list_users(self.tid)), 1)
        self.go()
        self.jar.clear()
        self.assertEqual(refused(sub="2002"), "other_account")
        self.app.db.execute("UPDATE core_users SET is_active = 0")
        self.assertEqual(refused(), "no_user")

    def test_an_answer_to_someone_elses_start_is_refused(self) -> None:
        self.assertIn("expired", self.go(state="forged"))
        self.assertIn("expired", self.call("GET", "/api/v1/auth/google/return?code=good&state=x")[1])
        self.assertIn("failed", self.go(code="bad"))
        self.assertEqual(self.opens(), 401)
        with mock.patch("packages.core.google_sign_in.MINUTES_TO_FINISH", -1):
            self.assertIn("expired", self.go())

    def test_a_starting_password_does_not_stop_google(self) -> None:
        self.app.db.execute("UPDATE core_users SET must_change_password = 1")
        self.go()
        self.assertEqual(self.opens(), 200)
        self.sign_in()
        self.assertEqual(self.opens(), 403)

    def test_settings_are_checked_with_google_and_kept_sealed(self) -> None:
        self.sign_in()
        for bad in ({"client_id": "abc", "client_secret": "right"}, {"client_id": CLIENT_ID, "client_secret": ""}, {"client_id": CLIENT_ID, "client_secret": "wrong"}):
            self.assertEqual(self.call("PUT", "/api/v1/core/sign-in-settings", bad)[0], 400)
        self.assertEqual(self.call("GET", "/api/v1/auth/options")[1], {"google": True})
        status, body = self.call("GET", "/api/v1/core/sign-in-settings")
        self.assertEqual((status, body), (200, {"client_id": CLIENT_ID, "return_address": "http://localhost:8092/api/v1/auth/google/return"}))
        self.assertNotIn("right", self.app.db.fetchone("SELECT secret_sealed FROM core_sign_in_providers")["secret_sealed"])
        self.call("DELETE", "/api/v1/core/sign-in-settings")
        self.assertEqual(self.call("GET", "/api/v1/auth/options")[1], {"google": False})
        self.assertEqual(self.call("POST", "/api/v1/auth/google/start", {})[0], 400)
        self.app.auth.create_user(self.tid, "s@x.in", "Seller", PASSWORD, roles=["SalesManager"])
        self.call("POST", "/api/v1/auth/login", {"email": "s@x.in", "password": PASSWORD})
        self.assertEqual(self.call("GET", "/api/v1/core/sign-in-settings")[0], 403)


class TestConnection(SignInCase):
    def serve(self) -> Any:
        server = create_server(self.app, "127.0.0.1", 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_https_with_our_own_certificate(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            made = ensure_certificate(folder, ["192.168.1.77"])
            self.assertEqual(os.stat(made.key).st_mode & 0o077, 0)
            with open(made.ca) as fh:
                trusted = fh.read()
            ensure_certificate(folder, ["192.168.1.78"])  # a new address needs a new certificate, but nothing new to trust
            with open(made.ca) as fh:
                self.assertEqual(fh.read(), trusted)
            with self.assertRaises(RuntimeError):
                ensure_certificate(folder, ["shop.example.com"])
            server = self.serve()
            server.use_https(made.cert, made.key)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            browser = http.client.HTTPSConnection("localhost", server.server_port, context=ssl.create_default_context(cafile=made.ca), timeout=10)
            browser.request("POST", "/api/v1/auth/login", json.dumps({"email": EMAIL, "password": PASSWORD}), {"X-TarasAI-App": "1"})
            answer = browser.getresponse()
            self.assertEqual(answer.status, 200)
            self.assertIn("; Secure", answer.headers["Set-Cookie"])
            self.assertIn("script-src 'self'", answer.headers["Content-Security-Policy"])
            self.assertIsNone(answer.headers["Access-Control-Allow-Origin"])
            answer.read()
            browser.close()

    def test_plain_http_from_another_device_is_refused(self) -> None:
        server = self.serve()
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def ask(**headers: str) -> int:
            browser = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            browser.request("GET", "/api/v1/setup", headers={k.replace("_", "-"): v for k, v in headers.items()})
            status = browser.getresponse().status
            browser.close()
            return status

        self.assertEqual(ask(), 200)
        with mock.patch("apps.api.server.ipaddress.ip_address", return_value=mock.Mock(is_loopback=False)):  # as if from elsewhere
            self.assertEqual(ask(Host="192.168.1.5:8092"), 403)
            self.assertEqual(ask(Host="192.168.1.5:8092", X_Forwarded_Proto="https"), 200)
            self.assertEqual(ask(Host="localhost:8092"), 200)


if __name__ == "__main__":
    unittest.main()
