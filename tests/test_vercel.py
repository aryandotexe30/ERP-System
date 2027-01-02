from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
from http.server import ThreadingHTTPServer
from unittest import mock

from apps.api.server import SAFETY_HEADERS
from packages.core import background
from packages.core.config import AppConfig
from packages.core.db.sqlite_adapter import SQLiteAdapter
from packages.core.storage import DatabaseStorageAdapter

try:
    import psycopg2
    from api import index
except ImportError:  # the ordinary installation has no PostgreSQL driver
    psycopg2 = index = None  # type: ignore[assignment]

SERVER = os.environ.get("TEST_POSTGRES_URL", "")  # such as postgresql://postgres@127.0.0.1:5432/postgres
OWNER = {"company_name": "Shree Pumps", "gstin": "", "state_code": "24", "full_name": "Meera Shah", "email": "meera@example.in", "password": "Own-Pass-1"}
CODE, CRON = "a-long-setup-code", "c" * 20


class PartsTests(unittest.TestCase):
    def test_files_in_the_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = SQLiteAdapter(os.path.join(tmp, "x.db"))
            files = DatabaseStorageAdapter(db)
            files.put("t1", "a/one.pdf", b"\x00\xff1")
            files.put("t1", "a/one.pdf", b"\x00\xff2")
            files.put("t2", "a/one.pdf", b"other")
            self.assertEqual(files.get("t1", "a/one.pdf"), b"\x00\xff2")
            self.assertEqual(files.list_keys("t1", "a/"), ["a/one.pdf"])
            self.assertTrue(files.delete("t1", "a/one.pdf"))
            self.assertFalse(files.delete("t1", "a/one.pdf"))
            self.assertRaises(FileNotFoundError, files.get, "t1", "a/one.pdf")
            self.assertEqual(files.get("t2", "a/one.pdf"), b"other")
            db.close()

    def test_waits_for_work_begun_by_work(self) -> None:
        done = []
        def inner() -> None:
            time.sleep(0.05)
            done.append("inner")
        with background.collected() as began:
            background.start(lambda: background.start(inner))
        background.wait(began)
        self.assertEqual(done, ["inner"])

    def test_pages_from_vercel_carry_the_same_safety_headers(self) -> None:
        with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "vercel.json"), encoding="utf-8") as fh:
            rules = json.load(fh)["headers"]
        self.assertEqual({h["key"]: h["value"] for h in rules[0]["headers"]}, SAFETY_HEADERS)

    def test_the_build_hands_over_every_module_file(self) -> None:
        """Vercel then sends the same files as Python would, under the same addresses."""
        from packages.core.module_registry import ModuleRegistry
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        registry = ModuleRegistry(os.path.join(root, "packages", "modules"))
        registry.discover()
        wanted, built = {}, {}
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["sh", os.path.join(root, "deploy", "vercel_build.sh"), tmp], check=True)
            for found, places in ((wanted, [(m, x.static_dir) for m, x in registry.manifests.items() if x.static_dir]), (built, [("", os.path.join(tmp, "modules"))])):
                for start, folder in places:
                    for where, _, names in os.walk(folder):
                        for name in names:
                            with open(os.path.join(where, name), "rb") as fh:
                                found[os.path.normpath(os.path.join(start, os.path.relpath(where, folder), name))] = fh.read()
        self.assertIn(os.path.join("manufacturing", "ui.js"), built)
        self.assertEqual(built, wanted)

    def test_setup_code(self) -> None:
        from apps.api.app import ERPApplication
        with tempfile.TemporaryDirectory() as tmp:
            app = ERPApplication(AppConfig.from_env(db_path=os.path.join(tmp, "x.db"), storage_dir=tmp, setup_code=CODE))
            ask = lambda body, place="1.1.1.1": app.handle_api("POST", "/api/v1/setup", {}, {}, body, place)[0]  # noqa: E731
            self.assertTrue(json.loads(app.handle_api("GET", "/api/v1/setup", {}, {}, None)[2])["code_needed"])
            self.assertEqual([ask(OWNER), ask({**OWNER, "setup_code": "wrong"})], [403, 403])
            self.assertEqual([ask({**OWNER, "setup_code": "wrong"}) for _ in range(5)][-1], 429)
            self.assertEqual(ask({**OWNER, "setup_code": CODE}, "2.2.2.2"), 200)
            app.db.close()

    @unittest.skipUnless(index, "needs psycopg2")
    def test_finds_the_database(self) -> None:
        self.assertRaises(index.NotReady, index.database, {"DATABASE_URL": "file:x"})
        old = "postgresql://u:p%40@h:6543/postgres?pgbouncer=true&sslmode=require&connection_limit=1"
        self.assertEqual(index.database({"DATABASE_URL": old}), ("postgresql://u:p%40@h:6543/postgres?sslmode=require", "tarasai"))
        self.assertEqual(index.database({"DATABASE_URL": old, "TARASAI_DATABASE_URL": "postgres://new/x", "VERCEL_ENV": "preview"}), ("postgres://new/x", "tarasai_preview"))


@unittest.skipUnless(index and SERVER, "needs psycopg2 and TEST_POSTGRES_URL")
class OnPostgresTests(unittest.TestCase):
    def setUp(self) -> None:
        self.name = "t" + uuid.uuid4().hex[:12]
        self.admin = psycopg2.connect(SERVER)
        self.admin.autocommit = True
        self.admin.cursor().execute(f"CREATE DATABASE {self.name}")
        self.url = SERVER.rsplit("/", 1)[0] + "/" + self.name
        self.env = mock.patch.dict(os.environ, {"DATABASE_URL": self.url + "?pgbouncer=true", "SETUP_CODE": CODE, "CRON_SECRET": CRON})
        self.env.start()
        index.running = index.Running()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), index.handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = ""

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        if index.running._app:
            index.running._app.db.close()
        background.after_each.clear()
        self.env.stop()
        self.admin.cursor().execute(f"DROP DATABASE {self.name} WITH (FORCE)")
        self.admin.close()

    def call(self, method, path, body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=60)
        conn.request(method, path, json.dumps(body) if body is not None else None, {"X-TarasAI-App": "1", "X-Forwarded-Proto": "https", "X-Real-IP": "9.9.9.9", "Cookie": self.cookie, **headers})
        res = conn.getresponse()
        raw = res.read()
        if res.getheader("Set-Cookie"):
            self.assertIn("Secure", res.getheader("Set-Cookie"))
            self.cookie = res.getheader("Set-Cookie").split(";")[0]
        conn.close()
        return res.status, json.loads(raw) if raw[:1] in b"{[" else raw

    def set_up(self) -> None:
        """The company is there from the start. Its owner signs in with the password from the log."""
        self.assertFalse(self.call("GET", "/api/v1/setup")[1]["needed"])
        self.assertEqual(self.call("POST", "/api/v1/setup", {**OWNER, "setup_code": CODE})[0], 403)
        self.assertEqual(self.call("GET", "/api/v1/core/bootstrap")[0], 401)
        self.assertEqual(self.call("POST", "/api/v1/auth/login", {"email": "admin@tarasai.in", "password": self.first_password()})[0], 200)

    def first_password(self) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            index.tell_first_password(index.running.app())
        return out.getvalue().partition("password: ")[2].strip()

    def test_a_company_from_first_visit_to_second_start(self) -> None:
        self.set_up()
        status, boot = self.call("GET", "/api/v1/core/bootstrap")
        self.assertEqual((status, boot["company"]["name"], boot["storage_backend"]), (200, "My company", "database"))
        self.assertEqual(self.call("POST", "/api/v1/control-plane/backup", {})[0], 400)
        index.running = index.Running()  # Vercel starts another copy
        self.assertEqual(self.call("GET", "/api/v1/core/bootstrap")[1]["user"]["email"], "admin@tarasai.in")
        self.assertEqual(self.first_password(), "")

    def test_many_at_once_share_connections_and_start_once(self) -> None:
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(self.call("GET", "/api/v1/setup")[0])) for _ in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(answers, [200] * 20)
        for _ in range(20):
            self.call("GET", "/api/v1/setup")
        cur = self.admin.cursor()
        cur.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = %s", (self.name,))
        self.assertLessEqual(cur.fetchone()[0], 20)

    def test_two_copies_starting_on_an_empty_database(self) -> None:
        problems = []
        def go() -> None:
            try:
                index.start(dict(os.environ)).db.close()
            except Exception as exc:
                problems.append(exc)
        threads = [threading.Thread(target=go) for _ in range(3)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(problems, [])

    def test_statements_transactions_and_kept_reads(self) -> None:
        from packages.core.db.postgres_adapter import PostgresAdapter
        db, other = PostgresAdapter(self.url, "tarasai"), PostgresAdapter(self.url, "tarasai")
        try:
            db.executescript("CREATE TABLE core_tenants (id TEXT PRIMARY KEY, n INTEGER); INSERT INTO core_tenants VALUES ('a', 1)")
            n = lambda d=db: d.fetchone("SELECT n FROM core_tenants WHERE id = ?", ("a",))["n"]  # noqa: E731
            add = lambda d: d.execute("UPDATE core_tenants SET n = n + 1 WHERE id = ?", ("a",))  # noqa: E731
            idle = lambda: db._conn().info.transaction_status  # noqa: E731
            self.assertEqual((db.list_tables(), n(), idle()), (["core_tenants"], 1, 0))  # the schema is found, and nothing is left open
            add(db)
            self.assertEqual((n(other), idle()), (2, 0))  # others see it at once

            with db.remembering():
                row = db.fetchone("SELECT * FROM core_tenants")
                row["n"] = 99
                self.assertEqual(db.fetchone("SELECT * FROM core_tenants")["n"], 2)  # the caller's copy is its own
                self.assertEqual(n(), 2)
                add(other)
                self.assertEqual(n(), 2)  # kept
                with db.transaction():
                    db.lock_row("core_tenants", "a", "a")
                    self.assertEqual(n(), 3)  # read again under the lock
                add(other)
                self.assertEqual(n(), 4)
                add(db)
                self.assertEqual(n(), 5)  # a write forgets
            add(other)
            self.assertEqual(n(), 6)  # nothing is kept after the request

            with self.assertRaises(ZeroDivisionError), db.transaction():
                add(db)
                raise ZeroDivisionError
            self.assertEqual((n(), idle()), (6, 0))
            with self.assertRaises(psycopg2.Error):
                db.execute("SELECT nothing FROM core_tenants")
            self.assertEqual(n(), 6)  # the connection still works
            with self.assertRaises(psycopg2.Error):
                db.executescript("INSERT INTO core_tenants VALUES ('b', 1); SELECT nothing")
            self.assertEqual(len(db.fetchall("SELECT id FROM core_tenants")), 1)

            steps = []
            def second() -> None:
                with other.transaction():
                    other.lock_row("core_tenants", "a", "a")
                    steps.append("second")
            with db.transaction():
                db.lock_row("core_tenants", "a", "a")
                waits = threading.Thread(target=second)
                waits.start()
                time.sleep(0.3)
                n()  # a read does not end the transaction or let go of the lock
                steps.append("first")
            waits.join()
            self.assertEqual(steps, ["first", "second"])
        finally:
            db.close()
            other.close()

    def test_daily_run_needs_its_secret(self) -> None:
        self.assertEqual(self.call("GET", index.DAILY)[0], 401)
        self.assertEqual(self.call("GET", index.DAILY, Authorization=f"Bearer {CRON}"), (200, {"done": True}))

    def test_shares_a_database_without_touching_the_other_app(self) -> None:
        other = psycopg2.connect(self.url)
        other.autocommit = True
        cur = other.cursor()
        cur.execute("CREATE TABLE \"User\" (id TEXT); INSERT INTO \"User\" VALUES ('keep'); CREATE TABLE core_users (theirs TEXT)")
        self.set_up()
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
        self.assertEqual([r[0] for r in cur.fetchall()], ["User", "core_users"])
        cur.execute("SELECT (SELECT count(*) FROM \"User\"), (SELECT count(*) FROM core_users), (SELECT count(*) FROM tarasai.core_users)")
        self.assertEqual(cur.fetchone(), (1, 0, 1))
        other.close()

    def test_makes_and_keeps_its_own_secrets(self) -> None:
        del os.environ["SETUP_CODE"]
        first, second = (index.start(dict(os.environ)) for _ in range(2))
        self.assertEqual((first.config.jwt_secret, first.config.setup_code), (second.config.jwt_secret, second.config.setup_code))
        self.assertRegex(first.config.setup_code, r"^(\w{4}-){3}\w{4}$")
        self.assertGreaterEqual(len(first.config.jwt_secret), 60)
        first.db.close()
        second.db.close()


if __name__ == "__main__":
    unittest.main()
