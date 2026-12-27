from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.core.config import AppConfig
from packages.core.db.base import DatabaseAdapter
from packages.core.events import EventBus
from packages.core.utils import new_id, to_decimal, utc_now_iso

DEFAULT_CURRENCIES = [
    ("INR", "Indian Rupee", "₹", 2),
    ("USD", "US Dollar", "$", 2),
    ("EUR", "Euro", "€", 2),
    ("GBP", "British Pound", "£", 2),
    ("AED", "UAE Dirham", "د.إ", 2),
    ("SGD", "Singapore Dollar", "S$", 2),
]


class TenancyService:
    """Multi-tenant, multi-company, multi-branch, multi-currency & fiscal-year engine."""

    def __init__(self, db: DatabaseAdapter, config: AppConfig, events: EventBus) -> None:
        self.db = db
        self.config = config
        self.events = events
        self._seed_currencies()

    def _seed_currencies(self) -> None:
        for code, name, symbol, dp in DEFAULT_CURRENCIES:
            self.db.execute(
                "INSERT INTO core_currencies (code, name, symbol, decimal_places) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(code) DO NOTHING",
                (code, name, symbol, dp),
            )

    def ensure_default_tenant(self) -> Dict[str, Any]:
        existing = self.db.fetchone("SELECT * FROM core_tenants WHERE id = 'default'")
        if existing:
            return self._normalize_tenant(existing)
        return self.create_tenant(
            tenant_id="default",
            slug="default",
            name="Default MSME Enterprise",
            plan="enterprise",
            enabled_modules=["*"],
            deployment_mode=self.config.deployment_mode,
        )

    def create_tenant(
        self,
        slug: str,
        name: str,
        plan: str = "enterprise",
        enabled_modules: Optional[List[str]] = None,
        max_users: int = 500,
        max_companies: int = 20,
        storage_quota_mb: int = 10240,
        deployment_mode: Optional[str] = None,
        settings: Optional[Dict[str, Any]] = None,
        tenant_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        tid = tenant_id or new_id("ten")
        mode = deployment_mode or self.config.deployment_mode
        mods = enabled_modules if enabled_modules is not None else ["*"]
        now = utc_now_iso()
        self.db.execute(
            "INSERT INTO core_tenants (id, slug, name, deployment_mode, plan, status, enabled_modules_json, "
            "max_users, max_companies, storage_quota_mb, settings_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)",
            (
                tid,
                slug.lower().strip(),
                name.strip(),
                mode,
                plan,
                json.dumps(mods),
                max_users,
                max_companies,
                storage_quota_mb,
                json.dumps(settings or {}),
                now,
            ),
        )
        tenant = self.get_tenant(tid)
        self.events.publish(events_schema.CORE_TENANT_CREATED, {"tenant_id": tid, "slug": slug}, tenant_id=tid)
        assert tenant is not None
        return tenant

    def get_tenant(self, tenant_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT * FROM core_tenants WHERE id = ? OR slug = ?",
            (tenant_id, tenant_id),
        )
        return self._normalize_tenant(row) if row else None

    def list_tenants(self) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM core_tenants ORDER BY created_at ASC")
        return [self._normalize_tenant(r) for r in rows]

    def update_tenant_plan(
        self,
        tenant_id: str,
        plan: Optional[str] = None,
        enabled_modules: Optional[List[str]] = None,
        max_users: Optional[int] = None,
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        tenant = self.get_tenant(tenant_id)
        if not tenant:
            raise KeyError(f"Tenant not found: {tenant_id}")
        self.db.execute(
            "UPDATE core_tenants SET plan=?, enabled_modules_json=?, max_users=?, status=? WHERE id=?",
            (
                plan or tenant["plan"],
                json.dumps(enabled_modules if enabled_modules is not None else tenant["enabled_modules"]),
                max_users if max_users is not None else tenant["max_users"],
                status or tenant["status"],
                tenant["id"],
            ),
        )
        updated = self.get_tenant(tenant["id"])
        assert updated is not None
        return updated

    def resolve_tenant_id(self, header_tenant: Optional[str] = None, host: Optional[str] = None, jwt_tenant: Optional[str] = None) -> str:
        if self.config.is_onprem:
            self.ensure_default_tenant()
            return "default"
        if jwt_tenant:
            return jwt_tenant
        if header_tenant:
            found = self.get_tenant(header_tenant)
            if found:
                return found["id"]
        if host and "." in host:
            sub = host.split(":")[0].split(".")[0]
            if sub not in ("localhost", "127", "api", "www"):
                found = self.get_tenant(sub)
                if found:
                    return found["id"]
        self.ensure_default_tenant()
        return "default"

    def create_company(
        self,
        tenant_id: str,
        code: str,
        name: str,
        legal_name: str = "",
        tax_id: str = "",
        state_code: str = "27",
        country: str = "IN",
        base_currency: str = "INR",
        default_language: str = "en",
        address: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        tenant = self.get_tenant(tenant_id)
        if not tenant:
            raise KeyError(f"Tenant not found: {tenant_id}")
        existing_count = self.db.fetchone(
            "SELECT COUNT(*) AS c FROM core_companies WHERE tenant_id = ?",
            (tenant_id,),
        )
        if existing_count and int(existing_count["c"]) >= int(tenant["max_companies"]):
            raise ValueError("Company limit reached for tenant plan")
        cid = new_id("cmp")
        now = utc_now_iso()
        self.db.execute(
            "INSERT INTO core_companies (id, tenant_id, code, name, legal_name, tax_id, state_code, country, "
            "base_currency, default_language, address_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                cid,
                tenant_id,
                code.upper().strip(),
                name.strip(),
                legal_name or name.strip(),
                tax_id,
                state_code,
                country,
                base_currency,
                default_language,
                json.dumps(address or {}),
                now,
            ),
        )
        return self.get_company(tenant_id, cid)  # type: ignore[return-value]

    def get_company(self, tenant_id: str, company_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT * FROM core_companies WHERE tenant_id = ? AND (id = ? OR code = ?)",
            (tenant_id, company_id, company_id),
        )
        if not row:
            return None
        row["address"] = json.loads(row.pop("address_json") or "{}")
        return row

    def list_companies(self, tenant_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM core_companies WHERE tenant_id = ? ORDER BY created_at ASC", (tenant_id,))
        for r in rows:
            r["address"] = json.loads(r.pop("address_json") or "{}")
        return rows

    def ensure_default_company(self, tenant_id: str) -> Dict[str, Any]:
        companies = self.list_companies(tenant_id)
        if companies:
            return companies[0]
        cmp = self.create_company(
            tenant_id=tenant_id,
            code="HQ",
            name="Acme MSME Industries Pvt Ltd",
            legal_name="Acme MSME Industries Private Limited",
            tax_id="27AABCU9603R1ZM",
            state_code="27",
            country=self.config.default_country,
            base_currency=self.config.default_currency,
            default_language=self.config.default_language,
            address={"line1": "MIDC Industrial Area", "city": "Pune", "state": "Maharashtra", "pincode": "411019"},
        )
        self.create_branch(tenant_id, cmp["id"], "HO", "Head Office - Pune", city="Pune", state_code="27", is_head_office=True)
        self.create_fiscal_year(tenant_id, cmp["id"], "FY 2026-27", "2026-04-01", "2027-03-31")
        return cmp

    def create_branch(
        self,
        tenant_id: str,
        company_id: str,
        code: str,
        name: str,
        city: str = "",
        state_code: str = "",
        is_head_office: bool = False,
    ) -> Dict[str, Any]:
        bid = new_id("br")
        now = utc_now_iso()
        self.db.execute(
            "INSERT INTO core_branches (id, tenant_id, company_id, code, name, city, state_code, is_head_office, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (bid, tenant_id, company_id, code.upper().strip(), name.strip(), city, state_code, 1 if is_head_office else 0, now),
        )
        row = self.db.fetchone("SELECT * FROM core_branches WHERE id = ?", (bid,))
        assert row is not None
        return row

    def list_branches(self, tenant_id: str, company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if company_id:
            return self.db.fetchall(
                "SELECT * FROM core_branches WHERE tenant_id = ? AND company_id = ? ORDER BY code ASC",
                (tenant_id, company_id),
            )
        return self.db.fetchall("SELECT * FROM core_branches WHERE tenant_id = ? ORDER BY code ASC", (tenant_id,))

    def create_fiscal_year(
        self,
        tenant_id: str,
        company_id: str,
        name: str,
        start_date: str,
        end_date: str,
    ) -> Dict[str, Any]:
        fid = new_id("fy")
        self.db.execute(
            "INSERT INTO core_fiscal_years (id, tenant_id, company_id, name, start_date, end_date, is_closed, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
            (fid, tenant_id, company_id, name, start_date, end_date, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM core_fiscal_years WHERE id = ?", (fid,))
        assert row is not None
        return row

    def list_fiscal_years(self, tenant_id: str, company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if company_id:
            return self.db.fetchall(
                "SELECT * FROM core_fiscal_years WHERE tenant_id = ? AND company_id = ? ORDER BY start_date DESC",
                (tenant_id, company_id),
            )
        return self.db.fetchall("SELECT * FROM core_fiscal_years WHERE tenant_id = ? ORDER BY start_date DESC", (tenant_id,))

    def close_fiscal_year(self, tenant_id: str, fiscal_year_id: str) -> Dict[str, Any]:
        self.db.execute(
            "UPDATE core_fiscal_years SET is_closed = 1 WHERE tenant_id = ? AND id = ?",
            (tenant_id, fiscal_year_id),
        )
        row = self.db.fetchone("SELECT * FROM core_fiscal_years WHERE tenant_id = ? AND id = ?", (tenant_id, fiscal_year_id))
        if not row:
            raise KeyError(f"Fiscal year not found: {fiscal_year_id}")
        return row

    def is_date_locked(self, tenant_id: str, company_id: str, entry_date: str) -> bool:
        row = self.db.fetchone(
            "SELECT id FROM core_fiscal_years WHERE tenant_id = ? AND company_id = ? "
            "AND is_closed = 1 AND start_date <= ? AND end_date >= ?",
            (tenant_id, company_id, entry_date, entry_date),
        )
        return row is not None

    def set_fx_rate(self, tenant_id: str, from_currency: str, to_currency: str, rate: float, effective_date: str) -> Dict[str, Any]:
        rid = new_id("fx")
        self.db.execute(
            "INSERT INTO core_fx_rates (id, tenant_id, from_currency, to_currency, rate, effective_date, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (rid, tenant_id, from_currency.upper(), to_currency.upper(), str(to_decimal(rate)), effective_date, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM core_fx_rates WHERE id = ?", (rid,))
        assert row is not None
        return row

    def convert_amount(self, tenant_id: str, amount: float, from_currency: str, to_currency: str) -> float:
        fc, tc = from_currency.upper(), to_currency.upper()
        if fc == tc:
            return float(to_decimal(amount))
        row = self.db.fetchone(
            "SELECT rate FROM core_fx_rates WHERE tenant_id = ? AND from_currency = ? AND to_currency = ? "
            "ORDER BY effective_date DESC, created_at DESC LIMIT 1",
            (tenant_id, fc, tc),
        )
        if not row:
            raise ValueError(f"Missing FX rate for {fc} -> {tc}")
        return float(to_decimal(amount) * to_decimal(row["rate"]))

    def list_currencies(self) -> List[Dict[str, Any]]:
        return self.db.fetchall("SELECT * FROM core_currencies ORDER BY code ASC")

    def _normalize_tenant(self, row: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(row)
        out["enabled_modules"] = json.loads(out.pop("enabled_modules_json") or '["*"]')
        out["settings"] = json.loads(out.pop("settings_json") or "{}")
        return out
