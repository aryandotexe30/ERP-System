from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.contracts.core_contracts import AuthContract
from packages.core.config import AppConfig
from packages.core.db.base import DatabaseAdapter
from packages.core.events import EventBus
from packages.core.utils import new_id, utc_now_iso

SENSITIVE_PERMISSION_PREFIXES = ("platform.", "hrms.payroll.", "core.admin")

SYSTEM_ROLES = {
    "Admin": ["*"],
    "CFO": ["finance.*", "bi.*", "approvals.*", "inventory.read", "sales.read", "procurement.read"],
    "Accountant": ["finance.*", "inventory.read", "sales.read", "procurement.read"],
    "SalesManager": ["sales.*", "inventory.read", "finance.ar.read", "bi.read"],
    "ProcurementManager": ["procurement.*", "inventory.*", "finance.ap.read", "bi.read"],
    "WarehouseManager": ["inventory.*", "procurement.read", "sales.read"],
    "ManufacturingManager": ["manufacturing.*", "inventory.read", "inventory.write", "qms.read", "bi.read"],
    "QualityManager": ["qms.*", "inventory.read", "manufacturing.read", "bi.read"],
    "HRManager": ["hrms.*", "approvals.read", "bi.read"],
    "ProjectManager": ["projects.*", "hrms.read", "inventory.read", "finance.read", "bi.read"],
    "MaintenanceManager": ["cmms.*", "inventory.read", "manufacturing.read", "bi.read"],
    "FleetManager": ["fleet.*", "inventory.read", "bi.read"],
    "DocumentAdmin": ["dms.*", "bi.read"],
    "Auditor": ["*.read", "audit.read", "bi.read"],
    "Viewer": ["*.read"],
}


def _perm_matches(grants: List[str], permission: str) -> bool:
    if not permission:
        return True
    if permission.startswith("platform."):
        return "platform.admin" in grants or permission in grants
    is_sensitive = any(permission.startswith(pref) for pref in SENSITIVE_PERMISSION_PREFIXES)
    for g in grants:
        if g == "*" or g == permission:
            return True
        if g.endswith(".*") and permission.startswith(g[:-1]):
            return True
        if not is_sensitive and g.startswith("*.") and permission.endswith(g[1:]):
            return True
    return False


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt, hex_dk = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return hmac.compare_digest(dk.hex(), hex_dk)
    except ValueError:
        return False


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def generate_totp(secret_b32: str, for_time: Optional[int] = None, step: int = 30) -> str:
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    counter = int((for_time if for_time is not None else time.time()) // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def verify_totp(secret_b32: str, code: str) -> bool:
    now = int(time.time())
    return any(hmac.compare_digest(generate_totp(secret_b32, now + delta), str(code).strip()) for delta in (-30, 0, 30))


class AuthService(AuthContract):
    """Identity, JWT auth, RBAC + ABAC policies, TOTP 2FA, API keys & SSO/LDAP hook."""

    def __init__(self, db: DatabaseAdapter, config: AppConfig, events: EventBus) -> None:
        self.db = db
        self.config = config
        self.events = events

    def ensure_system_roles(self, tenant_id: str) -> Dict[str, str]:
        role_ids: Dict[str, str] = {}
        for role_name, perms in SYSTEM_ROLES.items():
            row = self.db.fetchone(
                "SELECT id FROM core_roles WHERE tenant_id = ? AND name = ?",
                (tenant_id, role_name),
            )
            if row:
                role_ids[role_name] = str(row["id"])
            else:
                rid = new_id("role")
                self.db.execute(
                    "INSERT INTO core_roles (id, tenant_id, name, description, permissions_json, is_system, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 1, ?)",
                    (rid, tenant_id, role_name, f"System role: {role_name}", json.dumps(perms), utc_now_iso()),
                )
                role_ids[role_name] = rid
        return role_ids

    def create_role(self, tenant_id: str, name: str, permissions: List[str], description: str = "") -> Dict[str, Any]:
        rid = new_id("role")
        self.db.execute(
            "INSERT INTO core_roles (id, tenant_id, name, description, permissions_json, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 0, ?)",
            (rid, tenant_id, name, description, json.dumps(permissions), utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM core_roles WHERE id = ?", (rid,))
        assert row is not None
        row["permissions"] = json.loads(row.pop("permissions_json") or "[]")
        return row

    def list_roles(self, tenant_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM core_roles WHERE tenant_id = ? ORDER BY name ASC", (tenant_id,))
        for r in rows:
            r["permissions"] = json.loads(r.pop("permissions_json") or "[]")
        return rows

    def create_user(
        self,
        tenant_id: str,
        email: str,
        full_name: str,
        password: str,
        roles: Optional[List[str]] = None,
        branch_id: Optional[str] = None,
        department: str = "General",
        language: str = "en",
        must_change_password: bool = False,
    ) -> Dict[str, Any]:
        self.ensure_system_roles(tenant_id)
        tenant = self.db.fetchone("SELECT max_users FROM core_tenants WHERE id = ?", (tenant_id,))
        if tenant:
            cnt = self.db.fetchone("SELECT COUNT(*) AS c FROM core_users WHERE tenant_id = ? AND is_active = 1", (tenant_id,))
            if cnt and int(cnt["c"]) >= int(tenant["max_users"]):
                raise ValueError("Active user limit reached for tenant plan")
        uid = new_id("usr")
        now = utc_now_iso()
        self.db.execute(
            "INSERT INTO core_users (id, tenant_id, email, full_name, password_hash, branch_id, department, language, "
            "is_active, mfa_enabled, must_change_password, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?)",
            (uid, tenant_id, email.lower().strip(), full_name.strip(), hash_password(password), branch_id, department, language, 1 if must_change_password else 0, now),
        )
        for role_name in (roles or ["Viewer"]):
            r = self.db.fetchone("SELECT id FROM core_roles WHERE tenant_id = ? AND (name = ? OR id = ?)", (tenant_id, role_name, role_name))
            if r:
                self.db.execute(
                    "INSERT INTO core_user_roles (tenant_id, user_id, role_id) VALUES (?, ?, ?) "
                    "ON CONFLICT(tenant_id, user_id, role_id) DO NOTHING",
                    (tenant_id, uid, r["id"]),
                )
        user = self.get_user(tenant_id, uid)
        self.events.publish(events_schema.CORE_USER_CREATED, {"user_id": uid, "email": email}, tenant_id=tenant_id)
        assert user is not None
        return user

    def issue_jwt(self, user: Dict[str, Any], ttl_seconds: int = 86400) -> str:
        header = {"alg": "HS256", "typ": "JWT"}
        now = int(time.time())
        payload = {
            "sub": user["id"],
            "tenant_id": user["tenant_id"],
            "email": user["email"],
            "roles": user.get("roles", []),
            "tv": int(user.get("token_version") or 0),
            "iat": now,
            "exp": now + ttl_seconds,
        }
        signing_input = f"{_b64url(json.dumps(header).encode())}.{_b64url(json.dumps(payload).encode())}"
        sig = hmac.new(self.config.jwt_secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
        return f"{signing_input}.{_b64url(sig)}"

    def verify_jwt(self, token: str) -> Optional[Dict[str, Any]]:
        try:
            parts = token.split(".")
            if len(parts) != 3:
                return None
            signing_input = f"{parts[0]}.{parts[1]}"
            expected = hmac.new(self.config.jwt_secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
            if not hmac.compare_digest(_b64url(expected), parts[2]):
                return None
            payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            return payload
        except Exception:
            return None

    def authenticate(self, tenant_id: str, email: str, password: str, totp_code: Optional[str] = None) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT * FROM core_users WHERE tenant_id = ? AND email = ? AND is_active = 1",
            (tenant_id, email.lower().strip()),
        )
        if not row or not verify_password(password, row["password_hash"]):
            return None
        if row["mfa_enabled"] and row["mfa_secret"]:
            if not totp_code or not verify_totp(row["mfa_secret"], totp_code):
                raise PermissionError("Invalid or missing 2FA TOTP code")
        user = self.get_user(tenant_id, row["id"])
        assert user is not None
        token = self.issue_jwt(user)
        return {"access_token": token, "token_type": "bearer", "user": user}

    def enable_mfa(self, tenant_id: str, user_id: str) -> Dict[str, Any]:
        secret_b32 = base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")
        self.db.execute(
            "UPDATE core_users SET mfa_enabled = 1, mfa_secret = ? WHERE tenant_id = ? AND id = ?",
            (secret_b32, tenant_id, user_id),
        )
        return {"user_id": user_id, "mfa_enabled": True, "secret": secret_b32, "sample_code": generate_totp(secret_b32)}

    def create_api_key(self, tenant_id: str, user_id: str, name: str, scopes: Optional[List[str]] = None) -> Dict[str, Any]:
        raw = f"erp_{secrets.token_urlsafe(24)}"
        prefix = raw[:12]
        key_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        kid = new_id("key")
        self.db.execute(
            "INSERT INTO core_api_keys (id, tenant_id, user_id, name, key_prefix, key_hash, scopes_json, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (kid, tenant_id, user_id, name, prefix, key_hash, json.dumps(scopes or ["*"]), utc_now_iso()),
        )
        return {"id": kid, "name": name, "api_key": raw, "prefix": prefix, "scopes": scopes or ["*"]}

    def change_password(self, tenant_id: str, user_id: str, old_password: str, new_password: str) -> Dict[str, Any]:
        if len(new_password or "") < 8:
            raise ValueError("New password must be at least 8 characters")
        row = self.db.fetchone("SELECT password_hash FROM core_users WHERE tenant_id = ? AND id = ?", (tenant_id, user_id))
        if not row or not verify_password(old_password, row["password_hash"]):
            raise PermissionError("Current password is incorrect")
        self.db.execute(
            "UPDATE core_users SET password_hash = ?, must_change_password = 0, token_version = COALESCE(token_version, 0) + 1 "
            "WHERE tenant_id = ? AND id = ?",
            (hash_password(new_password), tenant_id, user_id),
        )
        user = self.get_user(tenant_id, user_id)
        access_token = self.issue_jwt(user) if user else ""
        return {
            "user_id": user_id,
            "must_change_password": False,
            "access_token": access_token,
            "token_type": "bearer",
        }

    def authenticate_api_key(self, raw_key: str) -> Optional[Dict[str, Any]]:
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        row = self.db.fetchone("SELECT * FROM core_api_keys WHERE key_hash = ? AND is_active = 1", (key_hash,))
        if not row:
            return None
        user = self.get_user(row["tenant_id"], row["user_id"])
        if not user:
            return None
        user["api_key_scopes"] = json.loads(row["scopes_json"] or '["*"]')
        return user

    @staticmethod
    def scopes_allow(scopes: List[str], permission: str) -> bool:
        return _perm_matches(scopes, permission)

    def add_abac_policy(
        self,
        tenant_id: str,
        name: str,
        resource: str,
        action: str,
        conditions: Dict[str, Any],
        effect: str = "allow",
    ) -> Dict[str, Any]:
        pid = new_id("pol")
        self.db.execute(
            "INSERT INTO core_abac_policies (id, tenant_id, name, resource, action, effect, conditions_json, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (pid, tenant_id, name, resource, action, effect, json.dumps(conditions), utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM core_abac_policies WHERE id = ?", (pid,))
        assert row is not None
        row["conditions"] = json.loads(row.pop("conditions_json") or "{}")
        return row

    def check_abac(
        self,
        tenant_id: str,
        user_id: str,
        resource: str,
        action: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> bool:
        user = self.get_user(tenant_id, user_id)
        if not user:
            return False
        if "*" in user.get("permissions", []):
            return True
        policies = self.db.fetchall(
            "SELECT * FROM core_abac_policies WHERE tenant_id = ? AND is_active = 1 AND resource IN (?, '*') AND action IN (?, '*')",
            (tenant_id, resource, action),
        )
        if not policies:
            return self.has_permission(tenant_id, user_id, f"{resource}.{action}")
        ctx = context or {}
        allowed = False
        for pol in policies:
            conds = json.loads(pol["conditions_json"] or "{}")
            matches = True
            if "branch_match" in conds and conds["branch_match"]:
                if ctx.get("branch_id") and ctx.get("branch_id") != user.get("branch_id"):
                    matches = False
            if "department" in conds and conds["department"] != user.get("department"):
                matches = False
            if "max_amount" in conds and float(ctx.get("amount", 0)) > float(conds["max_amount"]):
                matches = False
            if matches:
                if pol["effect"] == "deny":
                    return False
                allowed = True
        return allowed

    def get_user_permissions(self, tenant_id: str, user_id: str) -> List[str]:
        rows = self.db.fetchall(
            "SELECT r.permissions_json FROM core_roles r "
            "JOIN core_user_roles ur ON ur.role_id = r.id AND ur.tenant_id = r.tenant_id "
            "WHERE ur.tenant_id = ? AND ur.user_id = ?",
            (tenant_id, user_id),
        )
        perms = set()
        for r in rows:
            for p in json.loads(r["permissions_json"] or "[]"):
                perms.add(p)
        return sorted(perms)

    def has_permission(self, tenant_id: str, user_id: str, permission: str) -> bool:
        if not permission:
            return True
        perms = self.get_user_permissions(tenant_id, user_id)
        return _perm_matches(perms, permission)

    def create_platform_admin(self, tenant_id: str, email: str, full_name: str, password: str) -> Dict[str, Any]:
        """Create a dedicated Cloud SaaS platform operator with explicit platform.admin scope."""
        existing = self.db.fetchone(
            "SELECT id FROM core_roles WHERE tenant_id = ? AND name = 'PlatformAdmin'",
            (tenant_id,),
        )
        if not existing:
            self.create_role(tenant_id, "PlatformAdmin", ["*", "platform.admin"], "Cloud SaaS platform operator")
        return self.create_user(tenant_id, email, full_name, password, roles=["PlatformAdmin"], department="Platform")

    def get_user(self, tenant_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT id, tenant_id, email, full_name, branch_id, department, language, is_active, mfa_enabled, must_change_password, token_version, sso_provider, created_at "
            "FROM core_users WHERE tenant_id = ? AND id = ?",
            (tenant_id, user_id),
        )
        if not row:
            return None
        role_rows = self.db.fetchall(
            "SELECT r.name FROM core_roles r JOIN core_user_roles ur ON ur.role_id = r.id "
            "WHERE ur.tenant_id = ? AND ur.user_id = ? ORDER BY r.name ASC",
            (tenant_id, user_id),
        )
        row["roles"] = [r["name"] for r in role_rows]
        row["permissions"] = self.get_user_permissions(tenant_id, user_id)
        return row

    def list_users(self, tenant_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT id FROM core_users WHERE tenant_id = ? ORDER BY created_at ASC",
            (tenant_id,),
        )
        return [u for r in rows if (u := self.get_user(tenant_id, r["id"])) is not None]
