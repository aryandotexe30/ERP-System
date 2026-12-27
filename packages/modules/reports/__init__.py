from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.reports.importer import ImportService
from packages.modules.reports.routes import register_routes
from packages.modules.reports.service import ReportsService


def _register_services(services: Dict[str, Any]) -> None:
    services["reports"] = ReportsService(services["db"])
    services["importer"] = ImportService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="reports",
        name="Reports and Import",
        version="1.0.0",
        db_prefix="rep_",
        description="GST figures by month, registers, customer and supplier statements, profit by item, and bringing in data from Excel",
        dependencies=["finance", "inventory", "procurement", "sales"],
        nav_items=[NavItem(id="reports", label="Reports", icon="ledger", route="#/module/reports", permission="finance.read", group="Core ERP", order=55)],
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/reports/ui.js",
        is_core_bundle=True,
    )
