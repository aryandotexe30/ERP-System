from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.finance.migrations import FINANCE_MIGRATIONS
from packages.modules.finance.routes import register_routes
from packages.modules.finance.service import FinanceService


def _register_services(services: Dict[str, Any]) -> None:
    services["finance"] = FinanceService(
        db=services["db"],
        events=services["events"],
        audit=services["audit"],
        tenancy=services["tenancy"],
        custom_fields=services["custom_fields"],
    )


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="finance",
        name="Finance & Accounting",
        version="1.0.0",
        db_prefix="fin_",
        description="Double-entry GL, AR/AP, Bank Rec, Cost Centers, Fixed Assets, GST/Tax & Financial Statements",
        dependencies=[],
        permissions=["finance.read", "finance.write", "finance.ar.read", "finance.ap.read", "finance.close"],
        nav_items=[
            NavItem(id="finance", label="Finance & Accounting", icon="wallet", route="#/finance", permission="finance.read", group="Core ERP", order=20),
        ],
        migrations=FINANCE_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        is_core_bundle=True,
    )
