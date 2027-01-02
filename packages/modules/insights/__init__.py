from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.insights.migrations import MIGRATIONS
from packages.modules.insights.routes import register_routes
from packages.modules.insights.service import InsightsService


def _register_services(services: Dict[str, Any]) -> None:
    services["insights"] = InsightsService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="insights",
        name="Profit Doctor",
        version="1.0.0",
        db_prefix="insights_",
        description="Why the business makes or loses money, what changed, and what each fix is worth",
        dependencies=["finance", "inventory", "sales", "reports", "books"],
        nav_items=[NavItem(id="insights", label="Profit Doctor", icon="check", route="#/module/insights", permission="finance.read", group="Core ERP", order=22)],
        migrations=MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/insights/ui.js",
        is_core_bundle=True,
    )
