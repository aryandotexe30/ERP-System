from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.leads.migrations import MIGRATIONS
from packages.modules.leads.routes import register_routes


def _register_services(services: Dict[str, Any]) -> None:
    from packages.modules.leads.service import LeadsService
    services["leads"] = LeadsService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="leads",
        name="Leads",
        version="1.0.0",
        db_prefix="lead_",
        description="Find possible customers, follow a plan to win each one, and see why leads are won or lost",
        dependencies=["sales", "inventory"],
        nav_items=[
            NavItem(id="leads", label="Leads", icon="search", route="#/module/leads", permission="sales.read", group="Core ERP", order=47),
            NavItem(id="lead_results", label="Leads won and lost", icon="report", route="#/module/lead_results", permission="sales.read", group="Core ERP", order=48),
        ],
        migrations=MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/leads/ui.js",
        is_core_bundle=True,
    )
