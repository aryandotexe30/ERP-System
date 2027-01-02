from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any, Dict, List, Optional

from packages.core.auth import hash_is_old, hash_password, verify_password
from packages.modules.dms_portals.common import Actor, choice, dt, new_id, required, text, utc_now_iso
from packages.modules.dms_portals.listeners import ListenersMixin

SESSION_HOURS, INVITE_DAYS = 12, 7
WINDOW_MINUTES, PER_EMAIL, PER_ADDRESS = 15, 8, 60
WRONG = "That email and password don't match"
ENDED = "Please sign in again"


class PortalSignInError(Exception):
    """The visitor is not signed in to a portal."""


class PortalAccount:
    """The outsider behind a portal request. Everything they may see hangs on these ids, which come from their session and never from the request."""

    def __init__(self, row: Dict[str, Any], party: Dict[str, Any]) -> None:
        self.id, self.tenant_id, self.company_id = row["id"], row["tenant_id"], row["company_id"]
        self.kind, self.party_id = row["kind"], row["party_id"]
        self.name, self.email = row["full_name"], row["email"]
        self.party = party
        self.actor = f"portal:{row['id']}"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _later(**delta: int) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(**delta)).replace(microsecond=0).isoformat()


class PortalAccountsMixin(ListenersMixin):
    """Logins for customers and suppliers. They live in their own table with their own tokens, so they can never act as staff."""

    _decoy_hash = hash_password(secrets.token_urlsafe(16))

    # ── Settings ───────────────────────────────────────────────────────────
    def portal_settings(self, tid: str, cid: str) -> Dict[str, Any]:
        row = self._row("dms_portal_settings", tid, company_id=cid) or {}
        return {"customer_on": bool(row.get("customer_on")), "supplier_on": bool(row.get("supplier_on")), "welcome": row.get("welcome", ""),
                "has_customers": self.has_table("sales_customers"), "has_suppliers": self.has_table("proc_vendors")}

    def save_portal_settings(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        values = {"customer_on": bool(data.get("customer_on")), "supplier_on": bool(data.get("supplier_on")), "welcome": text(data.get("welcome"), 500)}
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM dms_portal_settings WHERE tenant_id = ? AND company_id = ?", (tid, cid))
            self._insert("dms_portal_settings", {"tenant_id": tid, "company_id": cid, **values, "updated_at": utc_now_iso()})
            self._log(tid, who.id, "portal_settings", "dms_portal", cid, values)
        return self.portal_settings(tid, cid)

    # ── Accounts, managed by staff ─────────────────────────────────────────
    def list_accounts(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        parties = {k: self._parties(tid, cid, k) for k in ("customer", "supplier")}
        return [{**{k: r[k] for k in ("id", "kind", "party_id", "full_name", "email", "status", "last_login_at", "created_at")}, "party": parties[r["kind"]].get(r["party_id"], {}).get("name", "Removed")}
                for r in self._rows("dms_portal_accounts", tid, "created_at DESC", company_id=cid)]

    def portal_parties(self, tid: str, cid: str) -> Dict[str, Any]:
        return {f"{k}s": [{"id": p["id"], "name": p["name"], "email": p["email"]} for p in self._parties(tid, cid, k).values()] for k in ("customer", "supplier")}

    def invite(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        """Create a login and return a one-time link token. The person chooses their own password with it."""
        required(data, party_id="A business", full_name="A name", email="An email")
        kind = choice(data.get("kind"), "Portal", ("customer", "supplier"))
        email = text(data["email"], 200).lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Enter a full email address")
        with self.db.transaction(tid):
            party = self._parties(tid, cid, kind).get(text(data["party_id"]))
            if not party:
                raise KeyError(f"{kind.capitalize()} not found")
            if not int(party.get("is_active", 1)):
                raise ValueError(f"{party['name']} is switched off. Switch it on again first")
            if self._row("dms_portal_accounts", tid, email=email):
                raise ValueError("That email already has a portal login. Use another email, or send a new link from the list")
            row = {"id": new_id("pacc"), "tenant_id": tid, "company_id": cid, "kind": kind, "party_id": party["id"], "full_name": text(data["full_name"], 120), "email": email,
                   "status": "invited", "created_by": who.id, "created_at": utc_now_iso()}
            self._insert("dms_portal_accounts", row)
            self._log(tid, who.id, "portal_invited", "dms_portal_account", row["id"], {"kind": kind, "party_id": party["id"]})
            return {"id": row["id"], "invite": self._invite_token(tid, row["id"]), "days": INVITE_DAYS}

    def new_link(self, tid: str, cid: str, who: Actor, account_id: str) -> Dict[str, Any]:
        """A fresh link to set a password: for a lost invitation, a forgotten password, or to let someone back in."""
        with self.db.transaction(tid):
            row = self._get("dms_portal_accounts", tid, cid, account_id, "Login")
            self._drop_tokens(tid, row["id"])
            self._update("dms_portal_accounts", tid, row["id"], {"status": "invited", "password_hash": ""})
            self._log(tid, who.id, "portal_link_renewed", "dms_portal_account", row["id"])
            return {"id": row["id"], "invite": self._invite_token(tid, row["id"]), "days": INVITE_DAYS}

    def disable_account(self, tid: str, cid: str, who: Actor, account_id: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("dms_portal_accounts", tid, cid, account_id, "Login")
            self._drop_tokens(tid, row["id"])
            self._update("dms_portal_accounts", tid, row["id"], {"status": "disabled", "password_hash": ""})
            self._log(tid, who.id, "portal_disabled", "dms_portal_account", row["id"])
        return {"id": row["id"], "status": "disabled"}

    def _drop_tokens(self, tid: str, account_id: str, purpose: str = "") -> None:
        clause, params = (" AND purpose = ?", [purpose]) if purpose else ("", [])
        self.db.execute(f"DELETE FROM dms_portal_tokens WHERE tenant_id = ? AND account_id = ?{clause}", [tid, account_id, *params])

    def _token(self, tid: str, account_id: str, purpose: str, expires_at: str) -> str:
        token = secrets.token_urlsafe(32)
        self._insert("dms_portal_tokens", {"token_hash": _hash(token), "tenant_id": tid, "account_id": account_id, "purpose": purpose, "expires_at": expires_at, "created_at": utc_now_iso()})
        return token

    def _invite_token(self, tid: str, account_id: str) -> str:
        return self._token(tid, account_id, "invite", _later(days=INVITE_DAYS))

    # ── Signing in, by outsiders ───────────────────────────────────────────
    def _account_open(self, row: Optional[Dict[str, Any]]) -> Optional[PortalAccount]:
        """The account, if its portal is on and its customer or supplier is still active."""
        if not row or row["status"] == "disabled":
            return None
        party = self._parties(row["tenant_id"], row["company_id"], row["kind"]).get(row["party_id"])
        if not party or not int(party.get("is_active", 1)) or not self.portal_settings(row["tenant_id"], row["company_id"])[f"{row['kind']}_on"]:
            return None
        return PortalAccount(row, party)

    def _slow_down(self, tid: str, email: str, ip: str) -> None:
        since = _later(minutes=-WINDOW_MINUTES)
        by_email = self.db.fetchone("SELECT COUNT(*) AS c FROM dms_portal_attempts WHERE tenant_id = ? AND email = ? AND attempted_at > ?", (tid, email, since))
        by_ip = self.db.fetchone("SELECT COUNT(*) AS c FROM dms_portal_attempts WHERE tenant_id = ? AND ip_address = ? AND attempted_at > ?", (tid, ip, since))
        if int((by_email or {"c": 0})["c"]) >= PER_EMAIL or int((by_ip or {"c": 0})["c"]) >= PER_ADDRESS:
            raise PermissionError(f"Too many tries. Wait {WINDOW_MINUTES} minutes and try again")

    def _note_failure(self, tid: str, email: str, ip: str) -> None:
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM dms_portal_attempts WHERE tenant_id = ? AND attempted_at < ?", (tid, _later(days=-1)))
            self._insert("dms_portal_attempts", {"id": new_id("try"), "tenant_id": tid, "email": email, "ip_address": ip, "attempted_at": utc_now_iso()})

    def portal_sign_in(self, tid: str, email: Any, password: Any, ip: str) -> Dict[str, Any]:
        email, password = text(email).lower()[:200], str(password or "")[:200]
        self._slow_down(tid, email, ip)
        row = self._row("dms_portal_accounts", tid, email=email)
        # The same work and the same answer whether or not the email exists.
        right = verify_password(password, (row or {}).get("password_hash") or self._decoy_hash)
        account = self._account_open(row) if row and row["status"] == "active" and right else None
        if not account:
            self._note_failure(tid, email, ip)
            raise PortalSignInError(WRONG)
        if hash_is_old(row["password_hash"]):
            self._update("dms_portal_accounts", tid, account.id, {"password_hash": hash_password(password)})
        return self._start_session(account)

    def _start_session(self, account: PortalAccount) -> Dict[str, Any]:
        with self.db.transaction(account.tenant_id):
            self.db.execute("DELETE FROM dms_portal_tokens WHERE tenant_id = ? AND expires_at < ?", (account.tenant_id, utc_now_iso()))
            token = self._token(account.tenant_id, account.id, "session", _later(hours=SESSION_HOURS))
            self._update("dms_portal_accounts", account.tenant_id, account.id, {"last_login_at": utc_now_iso()})
            self._log(account.tenant_id, account.actor, "portal_signed_in", "dms_portal_account", account.id)
        return {"token": token, "kind": account.kind}

    def _by_token(self, tid: str, token: Any, purpose: str) -> Optional[Dict[str, Any]]:
        row = self._row("dms_portal_tokens", tid, token_hash=_hash(str(token or "")), purpose=purpose)
        if not row or row["expires_at"] < utc_now_iso():
            return None
        return self._row("dms_portal_accounts", tid, id=row["account_id"])

    def portal_account(self, tid: str, token: str) -> PortalAccount:
        """Who is asking. Checked again on every request, so switching a login off works at once."""
        row = self._by_token(tid, token, "session") if token else None
        account = self._account_open(row) if row and row["status"] == "active" else None
        if not account:
            raise PortalSignInError(ENDED)
        return account

    def invitation(self, tid: str, token: Any) -> Dict[str, Any]:
        account = self._account_open(self._by_token(tid, token, "invite"))
        if not account:
            raise KeyError("This link has expired or was already used. Ask for a new one")
        return {"full_name": account.name, "email": account.email, "party": account.party["name"], "company": self._company_name(tid, account.company_id)}

    def accept_invitation(self, tid: str, token: Any, password: Any) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._by_token(tid, token, "invite")
            account = self._account_open(row)
            if not row or not account:
                raise KeyError("This link has expired or was already used. Ask for a new one")
            self.db.lock_row("dms_portal_accounts", tid, account.id)
            if not self._by_token(tid, token, "invite"):  # used by another request while this one waited
                raise KeyError("This link has expired or was already used. Ask for a new one")
            self._set_password(account, password)
            self._update("dms_portal_accounts", tid, account.id, {"status": "active"})
            self._drop_tokens(tid, account.id)
            return self._start_session(account)

    def _set_password(self, account: PortalAccount, password: Any) -> None:
        password = str(password or "")
        if not 10 <= len(password) <= 200:
            raise ValueError("Use at least 10 characters")
        if password.lower() in (account.email, account.name.lower()):
            raise ValueError("Choose a password that isn't your name or email")
        self._update("dms_portal_accounts", account.tenant_id, account.id, {"password_hash": hash_password(password)})

    def change_portal_password(self, account: PortalAccount, data: Dict[str, Any], ip: str) -> Dict[str, Any]:
        """Also signs out every other device."""
        row = self._row("dms_portal_accounts", account.tenant_id, id=account.id) or {}
        self._slow_down(account.tenant_id, account.email, ip)
        if not verify_password(str(data.get("old_password") or "")[:200], row["password_hash"]):
            self._note_failure(account.tenant_id, account.email, ip)
            raise ValueError("The current password is not right")
        with self.db.transaction(account.tenant_id):
            self._set_password(account, data.get("new_password"))
            self._drop_tokens(account.tenant_id, account.id)
            return self._start_session(account)

    def portal_sign_out(self, account: PortalAccount, token: str) -> Dict[str, Any]:
        self.db.execute("DELETE FROM dms_portal_tokens WHERE tenant_id = ? AND token_hash = ?", (account.tenant_id, _hash(token)))
        return {"signed_out": True}
