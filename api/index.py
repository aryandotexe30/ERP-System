"""TarasAI on Vercel. Each request runs here; pages, styles and pictures come straight from apps/web.

Settings, in Vercel under Settings > Environment Variables:
  TARASAI_DATABASE_URL  a PostgreSQL database used by nothing else (DATABASE_URL is used when this is missing)
  JWT_SECRET    32 or more random characters; never change it, because saved passwords for email and AI are sealed with it
  SETUP_CODE    12 or more characters; asked for once, when the first company is made
  CRON_SECRET   16 or more random characters; lets Vercel's daily run in
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import os
import sys
import threading
import time
from typing import Any, Dict
from urllib.parse import urlparse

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


def settings(env: Dict[str, str]) -> AppConfig:
    url, secret, code = (env.get(name, "").strip() for name in ("TARASAI_DATABASE_URL", "JWT_SECRET", "SETUP_CODE"))
    # A database added on Vercel's Storage page with the prefix TARASAI gets one of these names, depending on who provides it
    url = url or next((env[n].strip() for n in ("TARASAI_POSTGRES_URL", "TARASAI_URL", "DATABASE_URL") if env.get(n, "").strip()), "")
    todo = []
    if not url.startswith(("postgres://", "postgresql://")):
        todo.append("TARASAI_DATABASE_URL: the address of a PostgreSQL database that nothing else uses.")
    if len(secret) < 32:
        todo.append("JWT_SECRET: 32 or more random characters.")
    if len(code) < 12:
        todo.append("SETUP_CODE: 12 or more characters. Only someone who knows it can create the first company.")
    if todo:
        raise NotReady("Add these under Settings > Environment Variables in Vercel, then deploy again:\n" + "\n".join(todo))
    return AppConfig.from_env(
        deployment_mode="onprem", db_backend="postgres", database_url=url, storage_backend="database", setup_code=code, hosted_function=True,
        jwt_secret=secret, license_secret=env.get("LICENSE_SECRET", "") or hashlib.sha256(b"license" + secret.encode()).hexdigest(),
    )


def start(config: AppConfig) -> ERPApplication:
    db = PostgresAdapter(config.database_url)
    try:
        tables = set(db.list_tables())
        if tables and "core_migrations" not in tables:
            # Another app's update could remove our tables, and a mix-up could harm its data
            raise NotReady("The database address points to a database that another app already uses. Create a new, empty one and put its address in TARASAI_DATABASE_URL.")
        with db.only_one("tarasai-start"):  # several copies can start at once, and only one may bring the tables up to date
            return ERPApplication(config)
    finally:
        db.close()


class Running:
    """The app, started by the first request and kept for the next ones."""

    def __init__(self) -> None:
        self._lock, self._app, self._pages = threading.Lock(), None, None
        self._next_round = 0.0

    def app(self) -> ERPApplication:
        with self._lock:
            if self._app is None:
                app = start(settings(dict(os.environ)))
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
        with app.db.only_one("tarasai-round", wait=False) as free:  # type: ignore[attr-defined]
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
            self._explain("TarasAI could not start. Check that TARASAI_DATABASE_URL is right and that the database is running. Vercel's Logs page has the details.")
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
            if path.startswith("/api/") and self._signed_in() and running.round_is_due():
                began.append(background.start(running.round, name="round"))
            background.wait(began)  # the answer is on its way; Vercel stops us when we return
        finally:
            app.db.hand_back()  # type: ignore[attr-defined]

    def _signed_in(self) -> bool:
        return "erp_session_" in self.headers.get("Cookie", "")

    def _daily(self) -> None:
        secret = os.environ.get("CRON_SECRET", "")
        if len(secret) < 16 or not hmac.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {secret}".encode()):
            self._send(401, {"Content-Type": "application/json"}, b'{"error":"Not allowed"}')
            return
        self._send(200, {"Content-Type": "application/json"}, json.dumps({"done": running.round()}).encode())

    def _explain(self, words: str) -> None:
        if self.path.startswith("/api/"):
            self._send(503, {"Content-Type": "application/json"}, json.dumps({"error": words}).encode())
        else:
            lines = "".join(f"<p>{html.escape(line)}</p>" for line in words.split("\n"))
            self._send(503, {"Content-Type": "text/html; charset=utf-8"}, f"<!doctype html><title>TarasAI</title><h1>Almost ready</h1>{lines}".encode())
