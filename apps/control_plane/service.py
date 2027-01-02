from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from packages.contracts.core_contracts import StorageContract
from packages.core.config import AppConfig
from packages.core.db.base import DatabaseAdapter
from packages.core.licensing import LicenseService
from packages.core.portability import export_tenant_bundle, import_tenant_bundle
from packages.core.tenancy import TenancyService
from packages.core.utils import utc_now_iso


class ControlPlaneService:
    """SaaS tenant provisioning, metering, licensing, On-Prem backup & Cloud <-> On-Prem portability."""

    def __init__(
        self,
        db: DatabaseAdapter,
        config: AppConfig,
        tenancy: TenancyService,
        licensing: LicenseService,
        storage: StorageContract,
    ) -> None:
        self.db = db
        self.config = config
        self.tenancy = tenancy
        self.licensing = licensing
        self.storage = storage

    def diagnostics(self) -> Dict[str, Any]:
        tables = self.db.list_tables()
        return {
            "status": "healthy",
            "deployment_mode": self.config.deployment_mode,
            "db_backend": self.db.backend_name,
            "storage_backend": self.config.storage_backend,
            "queue_backend": self.config.queue_backend,
            "ai_provider": self.config.ai_provider,
            "table_count": len(tables),
            "checked_at": utc_now_iso(),
        }

    def platform_diagnostics(self) -> Dict[str, Any]:
        return {**self.diagnostics(), "tenant_count": len(self.tenancy.list_tenants())}

    def usage_metering(self, tenant_id: str) -> Dict[str, Any]:
        users = self.db.fetchone("SELECT COUNT(*) AS c FROM core_users WHERE tenant_id = ?", (tenant_id,))
        companies = self.db.fetchone("SELECT COUNT(*) AS c FROM core_companies WHERE tenant_id = ?", (tenant_id,))
        invoices = self.db.fetchone("SELECT COUNT(*) AS c FROM fin_ar_invoices WHERE tenant_id = ?", (tenant_id,))
        items = self.db.fetchone("SELECT COUNT(*) AS c FROM inv_items WHERE tenant_id = ?", (tenant_id,))
        audit_cnt = self.db.fetchone("SELECT COUNT(*) AS c FROM core_audit_logs WHERE tenant_id = ?", (tenant_id,))
        files = self.storage.list_keys(tenant_id)
        return {
            "tenant_id": tenant_id,
            "active_users": int(users["c"]) if users else 0,
            "companies": int(companies["c"]) if companies else 0,
            "ar_invoices": int(invoices["c"]) if invoices else 0,
            "inventory_items": int(items["c"]) if items else 0,
            "audit_entries": int(audit_cnt["c"]) if audit_cnt else 0,
            "stored_files": len(files),
            "measured_at": utc_now_iso(),
        }

    def _needs_a_disk(self, what: str) -> None:
        if self.config.hosted_function:
            raise ValueError(f"{what} from your database provider's own page. This online copy has no disk of its own to keep a file on.")

    def backup_database(self, destination_dir: str = "./backups") -> Dict[str, Any]:
        self._needs_a_disk("Back up")
        os.makedirs(destination_dir, exist_ok=True)
        stamp = utc_now_iso().replace(":", "-").replace("+", "_")
        dest = os.path.join(destination_dir, f"erp_backup_{stamp}.db")
        self.db.backup_to(dest)
        return {"backup_path": dest, "size_bytes": os.path.getsize(dest), "created_at": utc_now_iso()}

    def export_tenant(self, tenant_id: str, output_dir: str = "./backups") -> Dict[str, Any]:
        self._needs_a_disk("Export")
        os.makedirs(output_dir, exist_ok=True)
        stamp = utc_now_iso().replace(":", "-").replace("+", "_")
        path = os.path.join(output_dir, f"tenant_{tenant_id}_{stamp}.zip")
        manifest = export_tenant_bundle(self.db, self.storage, tenant_id, path)
        return {"bundle_path": path, "manifest": manifest}

    def import_tenant(self, bundle_path: str, target_tenant_id: str = "") -> Dict[str, Any]:
        return import_tenant_bundle(self.db, self.storage, bundle_path, target_tenant_id)

    def provision_saas_tenant(
        self,
        slug: str,
        name: str,
        plan: str = "growth",
        enabled_modules: Optional[List[str]] = None,
        max_users: int = 50,
    ) -> Dict[str, Any]:
        tenant = self.tenancy.create_tenant(
            slug=slug, name=name, plan=plan,
            enabled_modules=enabled_modules or ["*"],
            max_users=max_users, deployment_mode="saas",
        )
        lic = self.licensing.issue_license(
            tenant["id"], enabled_modules=enabled_modules or ["*"],
            max_users=max_users, deployment_mode="saas", customer_name=name,
        )
        return {"tenant": tenant, "license_token": lic["token"]}
