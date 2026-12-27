from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
from typing import Any, Dict, List, Optional

from packages.core.config import AppConfig
from packages.core.db.base import DatabaseAdapter
from packages.core.utils import new_id, utc_now_iso


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


class LicenseService:
    """Online & air-gapped offline signed license tokens controlling modules, seats & mode."""

    def __init__(self, db: DatabaseAdapter, config: AppConfig) -> None:
        self.db = db
        self.config = config

    def issue_license(
        self,
        tenant_id: str,
        enabled_modules: List[str],
        max_users: int = 50,
        max_companies: int = 5,
        days_valid: int = 365,
        deployment_mode: str = "onprem",
        customer_name: str = "MSME Customer",
    ) -> Dict[str, Any]:
        issued = dt.date.today()
        expires = issued + dt.timedelta(days=days_valid)
        payload = {
            "lid": new_id("lic"),
            "tenant_id": tenant_id,
            "customer_name": customer_name,
            "deployment_mode": deployment_mode,
            "enabled_modules": enabled_modules,
            "max_users": max_users,
            "max_companies": max_companies,
            "issued_at": issued.isoformat(),
            "expires_at": expires.isoformat(),
        }
        body = _b64(json.dumps(payload, sort_keys=True).encode("utf-8"))
        sig = _b64(hmac.new(self.config.license_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
        token = f"ERP1.{body}.{sig}"
        self.db.execute(
            "INSERT INTO core_licenses (id, tenant_id, license_token, issued_at, expires_at, is_active) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            (payload["lid"], tenant_id, token, payload["issued_at"], payload["expires_at"]),
        )
        return {"token": token, "payload": payload}

    def verify_license(self, token: str) -> Dict[str, Any]:
        try:
            prefix, body, sig = token.strip().split(".", 2)
            if prefix != "ERP1":
                return {"valid": False, "reason": "Unsupported license format"}
            expected = _b64(hmac.new(self.config.license_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
            if not hmac.compare_digest(expected, sig):
                return {"valid": False, "reason": "Invalid cryptographic signature"}
            payload = json.loads(_b64d(body).decode("utf-8"))
            if payload.get("expires_at", "") < dt.date.today().isoformat():
                return {"valid": False, "reason": "License expired", "payload": payload}
            return {"valid": True, "payload": payload}
        except Exception as exc:
            return {"valid": False, "reason": str(exc)}

    def get_active_license(self, tenant_id: str) -> Optional[Dict[str, Any]]:
        if self.config.license_file:
            try:
                with open(self.config.license_file, "r", encoding="utf-8") as fh:
                    verified = self.verify_license(fh.read())
                return verified if verified["valid"] else None
            except OSError:
                return None
        row = self.db.fetchone(
            "SELECT license_token FROM core_licenses WHERE tenant_id = ? AND is_active = 1 ORDER BY issued_at DESC LIMIT 1",
            (tenant_id,),
        )
        if not row:
            return None
        return self.verify_license(row["license_token"])

    def is_module_enabled(self, tenant_id: str, module_id: str, tenant_modules: Optional[List[str]] = None) -> bool:
        if tenant_modules is not None:
            if "*" not in tenant_modules and module_id not in tenant_modules:
                return False
        if not self.config.enforce_license:
            return True
        active = self.get_active_license(tenant_id)
        if not active or not active.get("valid"):
            return module_id in ("finance", "inventory")  # grace core fallback
        mods = active["payload"].get("enabled_modules", [])
        return "*" in mods or module_id in mods

    def status_summary(self, tenant_id: str) -> Dict[str, Any]:
        active = self.get_active_license(tenant_id)
        if active and active.get("valid"):
            return {"enforced": self.config.enforce_license, "status": "licensed", **active["payload"]}
        return {
            "enforced": self.config.enforce_license,
            "status": "community_unrestricted" if not self.config.enforce_license else "unlicensed",
            "enabled_modules": ["*"],
            "deployment_mode": self.config.deployment_mode,
            "checked_at": utc_now_iso(),
        }
