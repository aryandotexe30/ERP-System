from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.planning.migrations import MIGRATIONS
from packages.modules.planning.routes import register_routes
from packages.modules.planning.service import PlanningService


def _register_services(services: Dict[str, Any]) -> None:
    services["planning"] = PlanningService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="planning",
        name="Stock planner",
        version="1.0.0",
        db_prefix="plan_",
        description="What to keep in stock and what to make to order, with forecasts per customer, lead times, minimum stock, risks and cash for the next 13 weeks",
        dependencies=["inventory", "sales", "procurement", "manufacturing", "finance"],
        nav_items=[NavItem(id="planning", label="Stock planner", icon="boxes", route="#/module/planning", permission="manufacturing.read", group="Operations", order=59)],
        migrations=MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/planning/ui.js",
    )
