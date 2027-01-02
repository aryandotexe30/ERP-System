"""Sign in with Google: OpenID Connect, authorization code flow with PKCE.

Google says who someone is. It never creates a user: only a person who is already in the company gets in, found by the
email Google has verified and, from the first time on, by their Google account number, so an address that changes hands
doesn't open the old owner's sign-in.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from packages.core.auth import AuthService
from packages.core.config import AppConfig
from packages.core.db.base import DatabaseAdapter
from packages.core.sealing import seal, unseal
from packages.core.utils import utc_now_iso

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
MINUTES_TO_FINISH = 10

Exchange = Callable[[Dict[str, str]], Dict[str, Any]]


class GoogleRefused(Exception):
    """The sign-in did not go through. `reason` is a short code that the sign-in page puts into words."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def ask_google(fields: Dict[str, str]) -> Dict[str, Any]:
    """Send a code to Google's token address and return the answer, also when that is an error."""
    request = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(fields).encode("ascii"))
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            return json.loads(answer.read(200_000))
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read(200_000))
        except ValueError:
            return {"error": "unreadable"}
    except (OSError, ValueError):
        raise GoogleRefused("unreachable") from None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class GoogleSignIn:
    def __init__(self, db: DatabaseAdapter, config: AppConfig, auth: AuthService, exchange: Exchange = ask_google) -> None:
        self.db, self.config, self.auth, self.exchange = db, config, auth, exchange

    # ── Setting it up ──────────────────────────────────────────────────────
    def _keys(self, tenant_id: str) -> Optional[Tuple[str, str]]:
        row = self.db.fetchone("SELECT client_id, secret_sealed FROM core_sign_in_providers WHERE tenant_id = ? AND provider = 'google'", (tenant_id,))
        try:
            return (row["client_id"], unseal(self.config.jwt_secret, tenant_id, row["secret_sealed"])) if row else None
        except ValueError:
            return None  # sealed by another installation, such as the one this database was copied from

    def client_id(self, tenant_id: str) -> str:
        """The saved client ID, or "" when Google sign-in can't be used."""
        keys = self._keys(tenant_id)
        return keys[0] if keys else ""

    def save(self, tenant_id: str, client_id: str, client_secret: str, return_address: str) -> None:
        """Keep the ID and secret, after Google has confirmed that they belong together."""
        client_id, client_secret = str(client_id or "").strip(), str(client_secret or "").strip()
        if not re.fullmatch(r"[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com", client_id):
            raise ValueError("The client ID should end in .apps.googleusercontent.com")
        if not client_secret:
            raise ValueError("Enter the client secret")
        try:
            # A made-up code: with the right ID and secret, Google complains about the code. With wrong ones, about the client.
            error = self.exchange({"client_id": client_id, "client_secret": client_secret, "code": "check", "grant_type": "authorization_code", "redirect_uri": return_address}).get("error")
        except GoogleRefused:
            raise ValueError("Google can't be reached, so the ID and secret can't be checked. Connect to the internet and save again") from None
        if error == "redirect_uri_mismatch":
            raise ValueError(f"Google doesn't know this app's address yet. Add {return_address} to the client's authorised redirect URIs, wait five minutes and save again")
        if error != "invalid_grant":
            raise ValueError("Google doesn't accept this client ID and secret. Copy both again from Google")
        with self.db.transaction(tenant_id):
            self.remove(tenant_id)
            self.db.execute(
                "INSERT INTO core_sign_in_providers (tenant_id, provider, client_id, secret_sealed, updated_at) VALUES (?, 'google', ?, ?, ?)",
                (tenant_id, client_id, seal(self.config.jwt_secret, tenant_id, client_secret), utc_now_iso()),
            )

    def remove(self, tenant_id: str) -> None:
        self.db.execute("DELETE FROM core_sign_in_providers WHERE tenant_id = ? AND provider = 'google'", (tenant_id,))

    # ── Signing in ─────────────────────────────────────────────────────────
    def start(self, tenant_id: str, return_address: str) -> Dict[str, str]:
        """Google's address to go to, and a sealed note for the browser to bring back."""
        client_id = self.client_id(tenant_id)
        if not client_id:
            raise GoogleRefused("not_set_up")
        note = {"state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24), "verifier": secrets.token_urlsafe(48), "tenant": tenant_id, "address": return_address, "until": int(time.time()) + MINUTES_TO_FINISH * 60}
        query = {
            "client_id": client_id, "redirect_uri": return_address, "response_type": "code", "scope": "openid email profile",
            "state": note["state"], "nonce": note["nonce"], "prompt": "select_account",
            "code_challenge": _b64(hashlib.sha256(str(note["verifier"]).encode("ascii")).digest()), "code_challenge_method": "S256",
        }
        return {"url": f"{AUTH_URL}?{urllib.parse.urlencode(query)}", "note": seal(self.config.jwt_secret, "google", json.dumps(note))}

    def finish(self, sealed_note: str, query: Dict[str, str]) -> Dict[str, Any]:
        """The user that Google vouches for."""
        try:
            note = json.loads(unseal(self.config.jwt_secret, "google", sealed_note))
        except (ValueError, binascii.Error):
            raise GoogleRefused("expired") from None
        if note["until"] < time.time() or not secrets.compare_digest(note["state"].encode(), query.get("state", "").encode()):
            raise GoogleRefused("expired")
        if query.get("error") or not query.get("code"):
            raise GoogleRefused("cancelled" if query.get("error") == "access_denied" else "failed")
        keys = self._keys(note["tenant"])
        if not keys:
            raise GoogleRefused("not_set_up")
        answer = self.exchange({
            "client_id": keys[0], "client_secret": keys[1], "code": query["code"], "code_verifier": note["verifier"],
            "grant_type": "authorization_code", "redirect_uri": note["address"],
        })
        return self._user(note["tenant"], self._claims(answer.get("id_token"), keys[0], note["nonce"]))

    @staticmethod
    def _claims(token: Any, client_id: str, nonce: str) -> Dict[str, Any]:
        """Read Google's answer. It came straight from Google over HTTPS for our secret, which is what vouches for it."""
        try:
            body = str(token).split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            good = claims["iss"] in ISSUERS and claims["aud"] == client_id and claims["nonce"] == nonce and int(claims["exp"]) > time.time() and bool(claims["sub"])
        except (IndexError, KeyError, TypeError, ValueError):
            good, claims = False, {}
        if not good:
            raise GoogleRefused("failed")
        if claims.get("email_verified") is not True or not claims.get("email"):
            raise GoogleRefused("not_verified")
        return claims

    def _user(self, tenant_id: str, claims: Dict[str, Any]) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT id, is_active, mfa_enabled, sso_subject FROM core_users WHERE tenant_id = ? AND email = ?", (tenant_id, str(claims["email"]).lower().strip()))
        if not row or not int(row["is_active"]):
            raise GoogleRefused("no_user")
        if int(row["mfa_enabled"] or 0):
            raise GoogleRefused("needs_code")
        if row["sso_subject"] and row["sso_subject"] != str(claims["sub"]):
            raise GoogleRefused("other_account")
        if not row["sso_subject"]:
            self.db.execute("UPDATE core_users SET sso_provider = 'google', sso_subject = ? WHERE tenant_id = ? AND id = ?", (str(claims["sub"]), tenant_id, row["id"]))
        user = self.auth.get_user(tenant_id, row["id"])
        assert user is not None
        return user
