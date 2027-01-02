from __future__ import annotations

import datetime as dt
import hmac
import os
import re
import sqlite3
from typing import Any, Dict, Optional

from apps.api.sign_in import COOKIE_HEADER, hand_over, register_sign_in_routes, session_cookie_name
from apps.control_plane.service import ControlPlaneService
from packages.core.audit import AuditService
from packages.core.auth import AuthService, check_new_password
from packages.core.config import AppConfig
from packages.core.core_migrations import CORE_MIGRATIONS
from packages.core.custom_fields import CustomFieldService
from packages.core.db.base import DatabaseAdapter
from packages.core.db.migrations import MigrationRunner
from packages.core.db.postgres_adapter import PostgresAdapter
from packages.core.db.sqlite_adapter import SQLiteAdapter
from packages.core.events import EventBus
from packages.core.google_sign_in import GoogleSignIn
from packages.core.http_router import HTTPError, Redirect, Request, Router
from packages.core.licensing import LicenseService
from packages.core.module_registry import ModuleRegistry
from packages.core.queue import InProcessJobQueue, PersistentJobQueue
from packages.core.sign_in_pace import SignInPace
from packages.core.storage import DatabaseStorageAdapter, LocalStorageAdapter, S3StorageAdapter
from packages.core.tenancy import TenancyService
from packages.core.workflow import ApprovalService


_UNIQUE_FIELD_LABELS = {
    "code": "Code",
    "sku": "SKU",
    "email": "Email",
    "asset_code": "Asset code",
    "name": "Name",
    "slug": "Slug",
    "batch_no": "Batch number",
    "serial_no": "Serial number",
    "client_txn_id": "Transaction ID",
    "journal_no": "Journal number",
    "field_key": "Field key",
}


def _format_integrity_error(exc: Exception, body: Any) -> str:
    """Turn a SQLite or PostgreSQL uniqueness/integrity error into a clear user-facing message."""
    raw = str(exc)
    col: Optional[str] = None
    val: Optional[str] = None

    # PostgreSQL DETAIL: Key (tenant_id, company_id, code)=(default, cmp_1, CUST-001) already exists.
    pg_match = re.search(r"Key \(([^)]+)\)=\(([^)]+)\) already exists", raw, re.IGNORECASE)
    if pg_match:
        cols = [c.strip() for c in pg_match.group(1).split(",")]
        vals = [v.strip() for v in pg_match.group(2).split(",")]
        for c, v in reversed(list(zip(cols, vals))):
            if c not in ("tenant_id", "company_id", "warehouse_id", "item_id"):
                col, val = c, v
                break
        if col is None and cols:
            col, val = cols[-1], vals[-1]
    else:
        # SQLite: UNIQUE constraint failed: sales_customers.tenant_id, sales_customers.company_id, sales_customers.code
        sq_match = re.search(r"UNIQUE constraint failed:\s*(.+)", raw, re.IGNORECASE)
        if sq_match:
            parts = [p.strip().split(".")[-1] for p in sq_match.group(1).split(",")]
            for c in reversed(parts):
                if c not in ("tenant_id", "company_id", "warehouse_id", "item_id"):
                    col = c
                    break
            if col is None and parts:
                col = parts[-1]

    if col and val is None and isinstance(body, dict) and col in body and body[col] is not None:
        raw_val = str(body[col]).strip()
        val = raw_val.upper() if col in ("code", "sku", "asset_code") else raw_val

    if col:
        label = _UNIQUE_FIELD_LABELS.get(col, col.replace("_", " ").capitalize())
        if val:
            return f"{label} {val} is already used"
        return f"{label} is already used"
    if "not null" in raw.lower() or getattr(exc, "pgcode", None) == "23502":
        return "A required field is missing"
    if "foreign key" in raw.lower() or getattr(exc, "pgcode", None) == "23503":
        return "Referenced record does not exist"
    return "A record with the same unique value already exists"


def _read_cookies(header: str) -> Dict[str, str]:
    """Cookies by name. An odd one, perhaps from another program on this computer, doesn't hide the rest."""
    return {name.strip(): value.strip() for name, _, value in (part.partition("=") for part in header.split(";")) if value}


class ERPApplication:
    """Unified Modular Monolith booting Core + Auto-Discovered Modules + Control Plane."""

    def __init__(self, config: Optional[AppConfig] = None) -> None:
        self.config = config or AppConfig.from_env()
        self.db: DatabaseAdapter = self._build_db()
        self.storage = self._build_storage()
        self.queue = PersistentJobQueue(self.db) if self.config.queue_backend == "persistent" else InProcessJobQueue()
        self.events = EventBus()
        self.migrator = MigrationRunner(self.db)
        self.migrator.run("core", CORE_MIGRATIONS)

        self.tenancy = TenancyService(self.db, self.config, self.events)
        self.audit = AuditService(self.db)
        self.auth = AuthService(self.db, self.config, self.events)
        self.google = GoogleSignIn(self.db, self.config, self.auth)
        self.ca_file = ""  # the certificate that other devices must trust, when this installation made its own
        self.sign_in_pace = SignInPace(self.config.jwt_secret)
        self.approvals = ApprovalService(self.db, self.events, self.audit)
        self.licensing = LicenseService(self.db, self.config)
        self.custom_fields = CustomFieldService(self.db)
        self.control_plane = ControlPlaneService(self.db, self.config, self.tenancy, self.licensing, self.storage)

        self.router = Router()
        self.services: Dict[str, Any] = {
            "config": self.config,
            "db": self.db,
            "storage": self.storage,
            "queue": self.queue,
            "events": self.events,
            "tenancy": self.tenancy,
            "audit": self.audit,
            "auth": self.auth,
            "approvals": self.approvals,
            "licensing": self.licensing,
            "custom_fields": self.custom_fields,
            "control_plane": self.control_plane,
        }

        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.repo_root = repo_root
        self.web_dir = os.path.join(repo_root, "apps", "web")
        self.registry = ModuleRegistry(os.path.join(repo_root, "packages", "modules"))
        self.registry.discover()
        self.registry.boot(self.migrator, self.router, self.services)
        self._register_core_routes()

    def _build_db(self) -> DatabaseAdapter:
        if self.config.db_backend == "postgres":
            return PostgresAdapter(self.config.database_url, self.config.db_schema)
        return SQLiteAdapter(self.config.db_path)

    def _build_storage(self) -> Any:
        if self.config.storage_backend == "s3":
            return S3StorageAdapter(self.config.s3_bucket, self.config.s3_region)
        if self.config.storage_backend == "database":
            return DatabaseStorageAdapter(self.db)
        return LocalStorageAdapter(self.config.storage_dir)

    def _register_core_routes(self) -> None:
        r = self.router

        @r.get("/api/v1/health", require_auth=False, tags=["System"])
        def health(req: Request) -> Any:
            return self.control_plane.diagnostics()

        @r.get("/api/v1/openapi.json", require_auth=False, tags=["System"])
        def openapi(req: Request) -> Any:
            return self.router.openapi_spec()

        @r.get("/api/v1/setup", require_auth=False, tags=["Setup"])
        def setup_status(req: Request) -> Any:
            sample = self.db.fetchone("SELECT id FROM core_users WHERE email = 'admin@msme-erp.local' AND must_change_password = 1")
            asks = {"code_needed": True} if self.config.setup_code else {}
            return {"needed": self._needs_setup(), "sample_company": bool(sample) and not self.config.is_saas, **asks}

        @r.post("/api/v1/setup", require_auth=False, tags=["Setup"])
        def run_setup(req: Request) -> Any:
            self._check_setup_code(str(req.json_dict().get("setup_code") or "").strip(), req.ip_address)
            return hand_over(self, req, self._set_up_company(req.json_dict()))

        register_sign_in_routes(self)

        @r.get("/api/v1/core/bootstrap", tags=["Core"])
        def bootstrap(req: Request) -> Any:
            user = req.require_user()
            tenant = self.tenancy.get_tenant(req.tenant_id) or self.tenancy.ensure_default_tenant()
            company = self.tenancy.ensure_default_company(req.tenant_id)
            mods = self.registry.metadata_list()
            nav = []
            for m in mods:
                if not self.licensing.is_module_enabled(req.tenant_id, m["id"], tenant.get("enabled_modules")):
                    continue
                for item in m["nav_items"]:
                    if self.auth.has_permission(req.tenant_id, user["id"], item["permission"]):
                        nav.append({**item, "module_id": m["id"], "frontend_script": m["frontend_script"]})
            nav.sort(key=lambda x: x.get("order", 50))
            return {
                "deployment_mode": self.config.deployment_mode,
                "db_backend": self.db.backend_name,
                "storage_backend": self.config.storage_backend,
                "user": user,
                "tenant": tenant,
                "company": company,
                "license": self.licensing.status_summary(req.tenant_id),
                "modules": mods,
                "nav_items": nav,
            }

        @r.get("/api/v1/core/users", permission="core.read", tags=["Core"])
        def list_users(req: Request) -> Any:
            return {"users": self.auth.list_users(req.tenant_id)}

        @r.post("/api/v1/core/users", permission="core.write", tags=["Core"])
        def create_user(req: Request) -> Any:
            d = req.json_dict()
            check_new_password(d["password"], d["email"], d["full_name"])
            return self.auth.create_user(req.tenant_id, d["email"], d["full_name"], d["password"], d.get("roles", ["Viewer"]), d.get("branch_id"), d.get("department", "General"), must_change_password=bool(d.get("must_change_password")))

        @r.get("/api/v1/core/roles", permission="core.read", tags=["Core"])
        def list_roles(req: Request) -> Any:
            return {"roles": self.auth.list_roles(req.tenant_id)}

        @r.post("/api/v1/core/roles", permission="core.admin", tags=["Core"])
        def create_role(req: Request) -> Any:
            d = req.json_dict()
            return self.auth.create_role(req.tenant_id, d["name"], d.get("permissions", []), d.get("description", ""))

        @r.get("/api/v1/core/companies", permission="core.read", tags=["Core"])
        def list_companies(req: Request) -> Any:
            return {"companies": self.tenancy.list_companies(req.tenant_id)}

        @r.get("/api/v1/core/audit-logs", permission="audit.read", tags=["Audit"])
        def audit_logs(req: Request) -> Any:
            return {
                "integrity": self.audit.verify_chain(req.tenant_id),
                "logs": self.audit.list_logs(req.tenant_id, req.query.get("entity_type"), req.query.get("entity_id")),
            }

        @r.get("/api/v1/core/approvals/pending", permission="approvals.read", tags=["Approvals"])
        def pending_approvals(req: Request) -> Any:
            return {"requests": self.approvals.list_pending(req.tenant_id)}

        @r.post("/api/v1/core/approvals/{request_id}/decide", permission="approvals.write", tags=["Approvals"])
        def decide_approval(req: Request) -> Any:
            d = req.json_dict()
            user = req.require_user()
            try:
                return self.approvals.decide(req.tenant_id, req.path_params["request_id"], user["id"], d["decision"], d.get("comment", ""))
            except PermissionError as exc:
                raise HTTPError(403, str(exc))

        @r.get("/api/v1/core/custom-fields", permission="core.read", tags=["Core"])
        def list_cf(req: Request) -> Any:
            return {"fields": self.custom_fields.list_fields(req.tenant_id, req.query.get("entity_type"))}

        @r.post("/api/v1/core/custom-fields", permission="core.write", tags=["Core"])
        def add_cf(req: Request) -> Any:
            d = req.json_dict()
            return self.custom_fields.define_field(req.tenant_id, d["entity_type"], d["field_key"], d["label"], d.get("field_type", "text"), d.get("options"), bool(d.get("required", False)))

        # Control Plane Routes (strict tenant isolation — platform.* never matched by tenant roles)
        @r.get("/api/v1/control-plane/status", permission="core.admin", tags=["Control Plane"])
        def cp_status(req: Request) -> Any:
            own_tenant = self.tenancy.get_tenant(req.tenant_id) or self.tenancy.ensure_default_tenant()
            return {
                "diagnostics": self.control_plane.diagnostics(),
                "metering": self.control_plane.usage_metering(req.tenant_id),
                "license": self.licensing.status_summary(req.tenant_id),
                "tenants": [own_tenant],
            }

        @r.get("/api/v1/control-plane/tenants", permission="platform.admin", tags=["Control Plane"])
        def cp_list_tenants(req: Request) -> Any:
            return {
                "diagnostics": self.control_plane.platform_diagnostics(),
                "tenants": self.tenancy.list_tenants(),
            }

        @r.post("/api/v1/control-plane/tenants", permission="platform.admin", tags=["Control Plane"])
        def cp_create_tenant(req: Request) -> Any:
            d = req.json_dict()
            return self.control_plane.provision_saas_tenant(d["slug"], d["name"], d.get("plan", "growth"), d.get("enabled_modules"), int(d.get("max_users", 50)))

        @r.post("/api/v1/control-plane/license/issue", permission="core.admin", tags=["Control Plane"])
        def cp_issue_license(req: Request) -> Any:
            user = req.require_user()
            d = req.json_dict()
            target_tenant = d.get("tenant_id", req.tenant_id)
            if self.config.is_saas and not self.auth.has_permission(req.tenant_id, user["id"], "platform.admin"):
                raise HTTPError(403, "Forbidden: issuing Cloud SaaS licenses requires platform.admin")
            if target_tenant != req.tenant_id and not self.auth.has_permission(req.tenant_id, user["id"], "platform.admin"):
                raise HTTPError(403, "Forbidden: cannot issue license for another tenant")
            return self.licensing.issue_license(
                target_tenant, d.get("enabled_modules", ["*"]),
                int(d.get("max_users", 50)), int(d.get("max_companies", 5)),
                int(d.get("days_valid", 365)), d.get("deployment_mode", self.config.deployment_mode),
                d.get("customer_name", "MSME Customer"),
            )

        @r.post("/api/v1/control-plane/license/verify", require_auth=False, tags=["Control Plane"])
        def cp_verify_license(req: Request) -> Any:
            d = req.json_dict()
            return self.licensing.verify_license(d.get("token", ""))

        @r.post("/api/v1/control-plane/backup", permission="core.admin", tags=["Control Plane"])
        def cp_backup(req: Request) -> Any:
            user = req.require_user()
            if self.config.is_saas and not self.auth.has_permission(req.tenant_id, user["id"], "platform.admin"):
                raise HTTPError(403, "Forbidden: full database backup in Cloud SaaS mode requires platform.admin")
            return self.control_plane.backup_database()

        @r.post("/api/v1/control-plane/export-tenant", permission="core.admin", tags=["Control Plane"])
        def cp_export(req: Request) -> Any:
            return self.control_plane.export_tenant(req.tenant_id)

    # ── First run ───────────────────────────────────────────────────────────
    def _needs_setup(self) -> bool:
        """An on-premise installation without any user. Cloud accounts are created by the provider instead."""
        return not self.config.is_saas and not self.db.fetchone("SELECT id FROM core_users LIMIT 1")

    def _check_setup_code(self, given: str, place: str) -> None:
        """Where strangers can open the address, only whoever installed it may make the first administrator."""
        if not self.config.setup_code:
            return
        wait = self.sign_in_pace.begin("setup", "setup", place)
        if wait:
            raise HTTPError(429, f"Too many wrong tries. Try again in {wait} second{'' if wait == 1 else 's'}.")
        if not hmac.compare_digest(given.encode("utf-8"), self.config.setup_code.encode("utf-8")):
            raise HTTPError(403, "That setup code isn't right. Whoever hosts TarasAI finds it in the server's log.")
        self.sign_in_pace.succeeded("setup", "setup", place)

    def _set_up_company(self, d: Dict[str, Any]) -> Dict[str, Any]:
        """Create the company and its first administrator, and sign them in. Works only while there are no users."""
        def field(name: str, label: str) -> str:
            value = str(d.get(name) or "").strip()
            if not value:
                raise ValueError(f"Enter {label}")
            return value

        business, owner = field("company_name", "the name of your business"), field("full_name", "your name")
        email, password = field("email", "your email"), str(d.get("password") or "")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Check the email address")
        check_new_password(password, email, owner, business)
        details = {"name": business, "legal_name": business, "gstin": d.get("gstin", ""), "state_code": field("state_code", "your state")}
        with self.db.transaction("default"):
            tid = self.tenancy.ensure_default_tenant()["id"]
            self.db.lock_row("core_tenants", tid, tid)  # two people setting up at once: the second one is refused
            if not self._needs_setup():
                raise PermissionError("This installation is already set up. Sign in instead.")
            company = next(iter(self.tenancy.list_companies(tid)), None)
            if not company:
                company = self.tenancy.create_company(tenant_id=tid, code="HQ", name=business, legal_name=business, tax_id="", state_code=details["state_code"], country=self.config.default_country, base_currency=self.config.default_currency, default_language=self.config.default_language, address={})
                self.tenancy.create_branch(tid, company["id"], "HO", "Head Office", state_code=details["state_code"], is_head_office=True)
                now = dt.date.today()
                year = now.year if now.month >= 4 else now.year - 1
                self.tenancy.create_fiscal_year(tid, company["id"], f"FY {year}-{(year + 1) % 100:02d}", f"{year}-04-01", f"{year + 1}-03-31")
            user = self.auth.create_user(tid, email, owner, password, roles=["Admin"], department="Management")
            self.services["documents"].update_profile(tid, company["id"], details, user["id"])
            self.services["finance"].ensure_default_coa(tid, company["id"])
            self.services["inventory"].ensure_default_warehouses(tid, company["id"])
        return self.auth.authenticate(tid, email, password)

    def seed_demo_data(self, allow_demo: bool = False) -> Dict[str, Any]:
        """Populate realistic MSME demo data idempotently across all modules."""
        if self.config.is_saas and not allow_demo:
            raise RuntimeError("Demo seeding is disabled in Cloud SaaS mode unless explicitly enabled")
        tenant = self.tenancy.ensure_default_tenant()
        tid = tenant["id"]
        company = self.tenancy.ensure_default_company(tid)
        cid = company["id"]
        self.auth.ensure_system_roles(tid)

        existing_admin = self.db.fetchone("SELECT id FROM core_users WHERE tenant_id = ? AND email = 'admin@msme-erp.local'", (tid,))
        if existing_admin:
            return {"status": "already_seeded", "tenant_id": tid, "company_id": cid}

        demo_admin_pw = os.environ.get("ERP_DEMO_ADMIN_PASSWORD", "Admin@1234")
        demo_user_pw = os.environ.get("ERP_DEMO_USER_PASSWORD", "Demo@1234")
        admin = self.auth.create_user(tid, "admin@msme-erp.local", "Aryan Banerjee", demo_admin_pw, roles=["Admin"], department="Executive", must_change_password=True)
        self.auth.create_user(tid, "cfo@msme-erp.local", "Priya Sharma", demo_user_pw, roles=["CFO"], department="Finance", must_change_password=True)
        self.auth.create_user(tid, "sales@msme-erp.local", "Rahul Verma", demo_user_pw, roles=["SalesManager"], department="Sales", must_change_password=True)

        fin = self.services["finance"]
        inv = self.services["inventory"]
        proc = self.services["procurement"]
        sales = self.services["sales"]

        fin.ensure_default_coa(tid, cid)
        fin.post_journal_entry(
            tid, cid,
            [{"account_code": "1010", "debit": 2500000, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": 2500000}],
            description="Initial Share Capital & Opening Bank Balance", actor_id=admin["id"],
        )
        cc_mfg = fin.create_cost_center(tid, cid, "CC-OPS", "Operations & Warehouse", "Operations")
        fin.set_budget(tid, cid, cc_mfg["id"], "6100", "FY 2026-27", 500000)
        fin.record_expense(tid, cid, "6100", 65000, "Monthly Factory Rent & Utilities", cost_center_id=cc_mfg["id"], actor_id=admin["id"])
        fin.create_fixed_asset(tid, cid, "FA-CNC-01", "CNC Milling Machine", "Machinery", "2026-04-01", 600000, 50000, 5, "SLM")

        whs = inv.ensure_default_warehouses(tid, cid)
        main_wh = whs["MAIN"]["id"]
        it1 = inv.create_item(tid, cid, "PUMP-100", "Industrial Water Pump 2HP", "Equipment", "PCS", 4500, 8200, 18, "8413", reorder_level=10, track_batch=True)
        it2 = inv.create_item(tid, cid, "VALVE-50", "Stainless Ball Valve 50mm", "Components", "PCS", 620, 1150, 18, "8481", reorder_level=25)
        it3 = inv.create_item(tid, cid, "MOTOR-3P", "3-Phase Electric Motor 5HP", "Motors", "PCS", 8900, 14500, 18, "8501", reorder_level=8)

        vnd1 = proc.create_vendor(tid, cid, "VND-001", "Bharat Precision Metals Ltd", "orders@bharatmetals.in", "9820011223", "27AABCB1234F1Z5", "UDYAM-MH-01-0012345")
        po = proc.create_po(
            tid, cid, vnd1["id"],
            [
                {"item_id": it1["id"], "description": it1["name"], "qty": 30, "unit_cost": 4500, "tax_rate": 18},
                {"item_id": it2["id"], "description": it2["name"], "qty": 20, "unit_cost": 620, "tax_rate": 18},
                {"item_id": it3["id"], "description": it3["name"], "qty": 15, "unit_cost": 8900, "tax_rate": 18},
            ],
            approval_threshold=9999999, actor_id=admin["id"],
        )
        grn = proc.receive_grn(
            tid, cid, po["id"], main_wh,
            [
                {"item_id": it1["id"], "qty_received": 30, "batch_no": "B-2026-01"},
                {"item_id": it2["id"], "qty_received": 20},
                {"item_id": it3["id"], "qty_received": 15},
            ],
            actor_id=admin["id"],
        )
        bill = proc.create_3way_matched_bill(tid, cid, grn["id"], vendor_invoice_no="BPM-INV-901", tds_rate=2.0, actor_id=admin["id"])
        fin.record_payment(tid, cid, "outbound", "vendor", vnd1["id"], 100000, bill_id=bill["id"], reference="NEFT-PARTIAL-01", actor_id=admin["id"])

        cust1 = sales.create_customer(tid, cid, "CUST-001", "Sahyadri Infra Solutions", "accounts@sahyadriinfra.in", "9811122334", "27AAACS5678G1Z9", "27", "West", "wholesale", 1000000)
        cust2 = sales.create_customer(tid, cid, "CUST-002", "Kaveri Agro Tech", "buy@kaveriagro.in", "9845099887", "29AAACK9012H1Z3", "29", "South", "standard", 500000)

        lead = sales.create_lead(tid, cid, "Vikram Deshmukh", "Deccan Builders", "vikram@deccanbuilders.in", "9765432100", "web", 320000, "West")
        sales.convert_lead_to_opportunity(tid, cid, lead["id"])

        so1 = sales.create_sales_order(
            tid, cid, cust1["id"],
            [{"item_id": it1["id"], "description": it1["name"], "qty": 12, "unit_price": 8200, "tax_rate": 18}],
            warehouse_id=main_wh, actor_id=admin["id"],
        )
        res1 = sales.deliver_and_invoice(tid, cid, so1["id"], main_wh, "BlueDart", "BD-778899", actor_id=admin["id"])
        fin.record_payment(tid, cid, "inbound", "customer", cust1["id"], 60000, invoice_id=res1["invoice"]["id"], reference="UPI-SAHYADRI-1", actor_id=admin["id"])

        # Add one overdue invoice for realistic Aging / AI Copilot demo
        fin.create_ar_invoice(
            tid, cid, cust2["id"], cust2["name"],
            [{"item_id": it3["id"], "description": it3["name"], "qty": 4, "unit_price": 14500, "tax_rate": 18}],
            issue_date="2026-10-01", due_date="2026-10-31", place_of_supply="29", company_state="27", actor_id=admin["id"],
        )

        # Offline POS batch sync demo
        sales.sync_pos_batch(
            tid, cid, main_wh,
            [{
                "client_txn_id": "DEMO-POS-0001",
                "items": [{"item_id": it2["id"], "name": it2["name"], "qty": 4, "unit_price": 1150, "tax_rate": 18}],
                "payments": [{"mode": "upi", "amount": 5428}],
                "customer_id": cust1["id"],
            }],
            actor_id=admin["id"],
        )

        self.licensing.issue_license(tid, ["*"], max_users=100, max_companies=10, days_valid=365, deployment_mode=self.config.deployment_mode, customer_name=company["name"])
        return {"status": "seeded", "tenant_id": tid, "company_id": cid, "admin_email": "admin@msme-erp.local"}

    def handle_api(
        self,
        method: str,
        path: str,
        query: Dict[str, str],
        headers: Dict[str, str],
        body: Any,
        ip_address: str = "",
    ) -> tuple:
        with self.db.remembering():
            return self._answer(method, path, query, headers, body, ip_address)

    def _answer(self, method: str, path: str, query: Dict[str, str], headers: Dict[str, str], body: Any, ip_address: str) -> tuple:
        from packages.core.http_router import json_response

        lower_headers = {k.lower(): v for k, v in headers.items()}
        route, path_params = self.router.match(method, path)
        if not route:
            return json_response({"error": f"Route not found: {method} {path}"}, 404)

        user: Optional[Dict[str, Any]] = None
        jwt_tenant: Optional[str] = None
        auth_header = lower_headers.get("authorization", "")
        api_key = lower_headers.get("x-api-key", "")
        cookies = _read_cookies(lower_headers.get("cookie", ""))
        session = cookies.get(session_cookie_name(self), "")
        if auth_header.lower().startswith("bearer "):
            user = self.auth.user_of_token(auth_header[7:].strip())
            jwt_tenant = user["tenant_id"] if user else None
        elif session and COOKIE_HEADER in lower_headers:  # only this app's own pages can send the header, so another site can't use the cookie
            user = self.auth.user_of_token(session)
            jwt_tenant = user["tenant_id"] if user else None
        elif api_key:
            user = self.auth.authenticate_api_key(api_key)
            if user:
                jwt_tenant = user["tenant_id"]

        header_tenant = lower_headers.get("x-tenant-id")
        if user and header_tenant:
            resolved_hdr = self.tenancy.get_tenant(header_tenant)
            if not resolved_hdr or resolved_hdr["id"] != user["tenant_id"]:
                return json_response({"error": "Cross-tenant access denied"}, 403)

        if route.require_auth or header_tenant or jwt_tenant:
            tenant_id = self.tenancy.resolve_tenant_id(
                header_tenant=header_tenant,
                host=lower_headers.get("host"),
                jwt_tenant=jwt_tenant,
            )
        else:
            tenant_id = "default"
        company_id = lower_headers.get("x-company-id", "")

        if route.require_auth and not user:
            return json_response({"error": "Authentication required"}, 401)
        # A starting password must be replaced before it opens anything. Someone who came in through Google didn't use it.
        if user and route.require_auth and int(user.get("must_change_password") or 0) == 1 and user.get("signed_in_with") != "google":
            if path not in ("/api/v1/auth/change-password", "/api/v1/auth/sign-out", "/api/v1/auth/session"):
                return json_response(
                    {"error": "Password change required before accessing this resource", "must_change_password": True},
                    403,
                )
        if route.module_id:
            tenant = self.tenancy.get_tenant(tenant_id)
            t_mods = tenant.get("enabled_modules") if tenant else None
            if not self.licensing.is_module_enabled(tenant_id, route.module_id, t_mods):
                return json_response({"error": f"Forbidden: module '{route.module_id}' is disabled for tenant"}, 403)
        if route.permission and user:
            if not self.auth.has_permission(tenant_id, user["id"], route.permission):
                return json_response({"error": f"Forbidden: missing permission '{route.permission}'"}, 403)
            key_scopes = user.get("api_key_scopes")
            if key_scopes is not None and not self.auth.scopes_allow(key_scopes, route.permission):
                return json_response({"error": f"Forbidden: API key scope does not permit '{route.permission}'"}, 403)

        req = Request(
            method=method.upper(),
            path=path,
            path_params=path_params,
            query=query,
            headers=lower_headers,
            body=body,
            tenant_id=tenant_id,
            company_id=company_id,
            user=user,
            ip_address=ip_address,
            cookies=cookies,
        )
        try:
            status, out, payload = json_response(route.handler(req), 200)
            return status, {**out, **({"Set-Cookie": req.set_cookies} if req.set_cookies else {})}, payload
        except Redirect as exc:
            return 302, {"Location": exc.location, "Cache-Control": "no-store", "Set-Cookie": req.set_cookies}, b""
        except HTTPError as exc:
            return json_response({"error": exc.message}, exc.status)
        except KeyError as exc:
            return json_response({"error": str(exc.args[0]) if exc.args else "Not found"}, 404)  # str(exc) would add quotes
        except PermissionError as exc:
            return json_response({"error": str(exc)}, 403)
        except ValueError as exc:
            return json_response({"error": str(exc)}, 400)
        except sqlite3.IntegrityError as exc:
            return json_response({"error": _format_integrity_error(exc, body)}, 400)
        except Exception as exc:
            pgcode = getattr(exc, "pgcode", None)
            msg_lower = str(exc).lower()
            if pgcode in ("23505", "23503", "23502", "23514") or "unique constraint" in msg_lower or "duplicate key" in msg_lower:
                return json_response({"error": _format_integrity_error(exc, body)}, 400)
            return json_response({"error": f"Internal server error: {exc}"}, 500)
