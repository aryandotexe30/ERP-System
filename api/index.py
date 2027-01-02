"""TarasAI on Vercel. Each request runs here; pages, styles and pictures come straight from apps/web.

It needs one setting, DATABASE_URL (or TARASAI_DATABASE_URL, which goes first): a PostgreSQL database. Another app may use the
same one, because TarasAI keeps its tables in a schema of its own: `tarasai`, or `tarasai_preview` for previews.

Its secrets are made at the first start and kept in that schema, as an ordinary installation keeps them in a file next to
its database. JWT_SECRET, SETUP_CODE and CRON_SECRET replace them when set.

It also makes a first company and its owner, so nobody meets a setup form. The owner's first password is random and appears
only in Vercel's log, until the owner has signed in once. OWNER_EMAIL chooses another sign-in name for a new installation.
"""
from __future__ import annotations

import hmac
import html
import json
import logging
import os
import secrets
import sys
import threading
import time
from typing import Any, Dict, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from apps.api.app import ERPApplication  # noqa: E402
from apps.api.server import make_handler  # noqa: E402
from packages.core import background  # noqa: E402
from packages.core.config import AppConfig  # noqa: E402
from packages.core.db.postgres_adapter import PostgresAdapter  # noqa: E402

logger = logging.getLogger(__name__)
DAILY = "/api/v1/system/daily"
EVERY_SECONDS = 60  # waiting messages and new mail, while somebody is using the app


class NotReady(Exception):
    """What the person hosting this still has to do, in words for them."""


LIBPQ = ("sslmode", "connect_timeout", "options", "application_name", "channel_binding")  # others in the address are for other drivers


def database(env: Dict[str, str]) -> Tuple[str, str]:
    """The address of the database, and the schema to use in it."""
    url = next((env[n].strip().strip('"') for n in ("TARASAI_DATABASE_URL", "DATABASE_URL") if env.get(n, "").strip()), "")
    if not url.startswith(("postgres://", "postgresql://")):
        raise NotReady("Add TARASAI_DATABASE_URL, the address of a PostgreSQL database, under Environment Variables in Vercel. Then deploy again.")
    parts = urlparse(url)
    url = parts._replace(query=urlencode([(k, v) for k, v in parse_qsl(parts.query) if k in LIBPQ])).geturl()
    return url, "tarasai_preview" if env.get("VERCEL_ENV") == "preview" else "tarasai"


def own_secrets(db: PostgresAdapter) -> Dict[str, str]:
    db.execute("CREATE TABLE IF NOT EXISTS hosting_secrets (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
    code = "-".join("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(4)) for _ in range(4))
    for name, value in (("JWT_SECRET", secrets.token_urlsafe(48)), ("LICENSE_SECRET", secrets.token_urlsafe(48)), ("SETUP_CODE", code)):
        db.execute("INSERT INTO hosting_secrets (name, value) VALUES (?, ?) ON CONFLICT (name) DO NOTHING", (name, value))
    return {r["name"]: r["value"] for r in db.fetchall("SELECT name, value FROM hosting_secrets")}


def make_owner(app: ERPApplication, email: str) -> None:
    """Fill in the setup form for an empty installation. The owner changes the details later under Settings."""
    if not app._needs_setup():
        return
    app.db.execute("INSERT INTO hosting_secrets (name, value) VALUES ('FIRST_PASSWORD', ?) ON CONFLICT (name) DO NOTHING", (secrets.token_urlsafe(15),))
    password = app.db.fetchone("SELECT value FROM hosting_secrets WHERE name = 'FIRST_PASSWORD'")["value"]  # type: ignore[index]
    owner = app._set_up_company({"company_name": "My company", "state_code": "27", "full_name": "Owner", "email": email, "password": password})["user"]
    app.auth.end_all_sessions(owner["tenant_id"], owner["id"])  # making the company also signed its owner in


def tell_first_password(app: ERPApplication) -> None:
    """Vercel shows its log only to the people of this project."""
    first = app.db.fetchone("SELECT value FROM hosting_secrets WHERE name = 'FIRST_PASSWORD'")
    if not first:
        return
    if app.db.fetchone("SELECT id FROM core_sessions LIMIT 1"):
        app.db.execute("DELETE FROM hosting_secrets WHERE name = 'FIRST_PASSWORD'")
        return
    owner = app.db.fetchone("SELECT email FROM core_users ORDER BY created_at LIMIT 1")
    print(f"TarasAI first sign-in: {owner['email']}  password: {first['value']}", flush=True)  # type: ignore[index]


def start(env: Dict[str, str]) -> ERPApplication:
    url, schema = database(env)
    lock = PostgresAdapter(url)
    try:
        with lock.only_one(f"{schema}-start"):  # several copies can start at once, and only one may bring the tables up to date
            db = PostgresAdapter(url, schema)
            try:
                kept = own_secrets(db)
            finally:
                db.close()
            kept.update({name: env[name].strip() for name in kept if env.get(name, "").strip()})
            app = ERPApplication(AppConfig.from_env(
                deployment_mode="onprem", db_backend="postgres", database_url=url, db_schema=schema, storage_backend="database", hosted_function=True,
                jwt_secret=kept["JWT_SECRET"], license_secret=kept["LICENSE_SECRET"], setup_code=kept["SETUP_CODE"],
            ))
            make_owner(app, env.get("OWNER_EMAIL", "").strip() or "admin@tarasai.in")
        print(f"TarasAI started in schema {schema}", flush=True)
        return app
    finally:
        lock.close()


class Running:
    """The app, started by the first request and kept for the next ones."""

    def __init__(self) -> None:
        self._lock, self._app, self._pages = threading.Lock(), None, None
        self._next_round = 0.0

    def app(self) -> ERPApplication:
        with self._lock:
            if self._app is None:
                app = start(dict(os.environ))
                background.after_each[:] = [app.db.hand_back]  # type: ignore[attr-defined]
                self._app, self._pages = app, make_handler(app)
            return self._app

    def pages(self) -> Any:
        self.app()
        return self._pages

    def round_is_due(self) -> bool:
        with self._lock:
            if time.monotonic() < self._next_round:
                return False
            self._next_round = time.monotonic() + EVERY_SECONDS
            return True

    def round(self) -> bool:
        """Send waiting messages and read new mail, unless another copy is doing it now."""
        app = self.app()
        dms = app.services.get("dms")
        with app.db.only_one(f"{app.config.db_schema}-round", wait=False) as free:  # type: ignore[attr-defined]
            if free and dms:
                dms.tick()
            return free


running = Running()


class handler(make_handler(None)):  # type: ignore[misc, arg-type]
    """The same pages and answers as the ordinary server, behind Vercel's own HTTPS."""

    def _is_private(self) -> bool:
        return True

    def _dispatch(self) -> None:
        try:
            app, pages = running.app(), running.pages()
        except NotReady as exc:
            self._explain(str(exc))
            return
        except Exception:
            logger.exception("TarasAI could not start")
            self._explain("TarasAI could not start. The database may be paused or its address may be wrong. Vercel's Logs page has the details.")
            return
        # Vercel writes this header itself, so a visitor can't make one up
        self.client_address = (self.headers.get("X-Real-IP") or self.headers.get("X-Forwarded-For", "").split(",")[0].strip() or self.client_address[0], 0)
        path = urlparse(self.path).path
        try:
            if path == DAILY:
                self._daily()
                return
            with background.collected() as began:
                pages._dispatch(self)
            self.wfile.flush()
            if path == "/api/v1/setup" and self.command == "GET":  # the first page and the sign-in page ask this
                tell_first_password(app)
            if path.startswith("/api/") and self._signed_in() and running.round_is_due():
                began.append(background.start(running.round, name="round"))
            background.wait(began)  # the answer is on its way; Vercel stops us when we return
        finally:
            app.db.hand_back()  # type: ignore[attr-defined]

    def _signed_in(self) -> bool:
        return "erp_session_" in self.headers.get("Cookie", "")

    def _daily(self) -> None:
        secret = os.environ.get("CRON_SECRET", "")
        if secret and not hmac.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {secret}".encode()):
            self._send(401, {"Content-Type": "application/json"}, b'{"error":"Not allowed"}')
            return
        if not running.round_is_due():  # without a secret anybody may ask, and gets no more than the app does by itself
            self._send(200, {"Content-Type": "application/json"}, b'{"done": false}')
            return
        self._send(200, {"Content-Type": "application/json"}, json.dumps({"done": running.round()}).encode())

    def _explain(self, words: str) -> None:
        if self.path.startswith("/api/"):
            self._send(503, {"Content-Type": "application/json"}, json.dumps({"error": words}).encode())
        else:
            lines = "".join(f"<p>{html.escape(line)}</p>" for line in words.split("\n"))
            self._send(503, {"Content-Type": "text/html; charset=utf-8"}, f"<!doctype html><title>TarasAI</title><h1>Almost ready</h1>{lines}".encode())
