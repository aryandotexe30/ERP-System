"""Signing in and out. The app's own pages get their session in a cookie that scripts can't read. Other programs get a token."""
from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING, Any, Dict
from urllib.parse import quote

from packages.core.auth import SESSION_SECONDS
from packages.core.google_sign_in import MINUTES_TO_FINISH, GoogleRefused
from packages.core.http_router import HTTPError, Redirect, Request

if TYPE_CHECKING:
    from apps.api.app import ERPApplication

COOKIE_HEADER = "x-tarasai-app"
GOOGLE_NOTE = "erp_google"
GOOGLE_PATH = "/api/v1/auth/google/return"


def session_cookie_name(app: "ERPApplication") -> str:
    """Browsers share cookies between ports, so two installations on one computer need names of their own."""
    return f"erp_session_{hashlib.sha256(b'cookie' + app.config.jwt_secret.encode()).hexdigest()[:10]}"


def _is_https(req: Request) -> bool:
    return req.headers.get("x-erp-https") == "1" or req.headers.get("x-forwarded-proto", "").lower() == "https"


def _cookie(req: Request, name: str, value: str, seconds: int, path: str = "/", same_site: str = "Strict") -> None:
    secure = "; Secure" if _is_https(req) else ""
    req.set_cookies.append(f"{name}={value}; Path={path}; Max-Age={seconds}; HttpOnly; SameSite={same_site}{secure}")


def hand_over(app: "ERPApplication", req: Request, signed_in: Dict[str, Any]) -> Dict[str, Any]:
    """Give a new session to whoever asked: our own pages in a cookie, and other programs as a token."""
    if COOKIE_HEADER not in req.headers:
        return signed_in
    _cookie(req, session_cookie_name(app), signed_in["access_token"], SESSION_SECONDS)
    return {k: v for k, v in signed_in.items() if k not in ("access_token", "token_type")}


def return_address(req: Request) -> str:
    """Where Google sends people back to. Google compares it with the list kept there, so a made-up Host leads nowhere."""
    host = req.headers.get("host", "")
    if not re.fullmatch(r"[A-Za-z0-9.-]+(:[0-9]{1,5})?", host):
        raise HTTPError(400, "Open TarasAI by its usual address and try again")
    return f"{'https' if _is_https(req) else 'http'}://{host}{GOOGLE_PATH}"


def register_sign_in_routes(app: "ERPApplication") -> None:
    r, auth = app.router, app.auth

    @r.post("/api/v1/auth/login", require_auth=False, tags=["Auth"])
    def login(req: Request) -> Any:
        d = req.json_dict()
        tid = app.tenancy.resolve_tenant_id(header_tenant=d.get("tenant_id") or req.headers.get("x-tenant-id"))
        email, device = str(d["email"]), str(d.get("device") or "")
        wait = app.sign_in_pace.begin(tid, email, req.ip_address, device)
        if wait:
            raise HTTPError(429, f"Too many wrong tries. Try again in {wait} second{'' if wait == 1 else 's'}.")
        try:
            res = auth.authenticate(tid, email, str(d["password"])[:1000], d.get("totp_code"))
        except PermissionError as exc:
            raise HTTPError(401, str(exc))
        if not res:
            raise HTTPError(401, "Invalid credentials")
        app.sign_in_pace.succeeded(tid, email, req.ip_address, device)
        res["device"] = app.sign_in_pace.new_device(tid, email)
        res["must_change_password"] = bool(res["user"].get("must_change_password"))
        return hand_over(app, req, res)

    @r.post("/api/v1/auth/change-password", tags=["Auth"])
    def change_password(req: Request) -> Any:
        d, user = req.json_dict(), req.require_user()
        return hand_over(app, req, auth.change_password(req.tenant_id, user["id"], str(d.get("old_password") or "")[:1000], str(d.get("new_password") or "")[:1000]))

    @r.post("/api/v1/auth/session", tags=["Auth"])
    def move_session(req: Request) -> Any:
        """Swap a token that an earlier version kept in the browser for a cookie."""
        user = req.require_user()
        if "api_key_scopes" in user:
            raise HTTPError(403, "A key for programs can't sign in")
        return hand_over(app, req, auth.start_session(user, user["signed_in_with"]))

    @r.post("/api/v1/auth/sign-out", tags=["Auth"])
    def sign_out(req: Request) -> Any:
        user = req.require_user()
        if req.json_dict().get("everywhere"):
            auth.end_all_sessions(req.tenant_id, user["id"])
        elif user.get("session_id"):
            auth.end_session(req.tenant_id, user["session_id"])
        _cookie(req, session_cookie_name(app), "", 0)
        return {"signed_out": True}

    # ── Google ─────────────────────────────────────────────────────────────
    @r.get("/api/v1/auth/options", require_auth=False, tags=["Auth"])
    def options(req: Request) -> Any:
        try:
            return {"google": bool(app.google.client_id(req.tenant_id))}
        except KeyError:
            return {"google": False}

    @r.post("/api/v1/auth/google/start", require_auth=False, tags=["Auth"])
    def google_start(req: Request) -> Any:
        tid = app.tenancy.resolve_tenant_id(header_tenant=req.json_dict().get("tenant_id") or req.headers.get("x-tenant-id"))
        try:
            going = app.google.start(tid, return_address(req))
        except GoogleRefused:
            raise HTTPError(400, "Google sign-in is not set up yet. Use your email and password.")
        # Lax, because the browser comes back here from Google's site
        _cookie(req, GOOGLE_NOTE, going["note"], MINUTES_TO_FINISH * 60, GOOGLE_PATH, "Lax")
        return {"url": going["url"]}

    @r.get(GOOGLE_PATH, require_auth=False, tags=["Auth"])
    def google_return(req: Request) -> Any:
        _cookie(req, GOOGLE_NOTE, "", 0, GOOGLE_PATH, "Lax")
        try:
            user = app.google.finish(req.cookies.get(GOOGLE_NOTE, ""), req.query)
        except GoogleRefused as exc:
            raise Redirect(f"/?google={quote(exc.reason)}#sign-in")
        _cookie(req, session_cookie_name(app), auth.start_session(user, "google")["access_token"], SESSION_SECONDS)
        raise Redirect("/?google=ok")

    @r.get("/api/v1/core/sign-in-settings", permission="core.admin", tags=["Auth"])
    def settings(req: Request) -> Any:
        return {"client_id": app.google.client_id(req.tenant_id), "return_address": return_address(req)}

    @r.put("/api/v1/core/sign-in-settings", permission="core.admin", tags=["Auth"])
    def save_settings(req: Request) -> Any:
        d = req.json_dict()
        app.google.save(req.tenant_id, d.get("client_id"), d.get("client_secret"), return_address(req))
        app.audit.log(req.tenant_id, req.require_user()["id"], "core.google_sign_in_on", "core_sign_in", "google", new_values={"client_id": app.google.client_id(req.tenant_id)})
        return settings(req)

    @r.delete("/api/v1/core/sign-in-settings", permission="core.admin", tags=["Auth"])
    def remove_settings(req: Request) -> Any:
        app.google.remove(req.tenant_id)
        app.audit.log(req.tenant_id, req.require_user()["id"], "core.google_sign_in_off", "core_sign_in", "google")
        return settings(req)
