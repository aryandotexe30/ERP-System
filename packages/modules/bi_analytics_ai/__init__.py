from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.bi_analytics_ai.migrations import BI_AI_MIGRATIONS
from packages.modules.bi_analytics_ai.routes import register_routes
from packages.modules.bi_analytics_ai.service import BIAnalyticsAIService


def _register_services(services: Dict[str, Any]) -> None:
    services["bi"] = BIAnalyticsAIService(
        db=services["db"],
        config=services["config"],
        custom_fields=services["custom_fields"],
        finance=services["finance"],
        inventory=services["inventory"],
    )


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="bi_analytics_ai",
        name="Home and analytics",
        version="1.0.0",
        db_prefix="bi_",
        description="Figures at a glance, answers to common questions by keyword, and checks for unusual entries",
        dependencies=["finance", "inventory", "procurement", "sales_crm_pos"],
        permissions=["bi.read", "bi.write", "ai.use"],
        nav_items=[
            NavItem(id="dashboard", label="Home", icon="chart", route="#/dashboard", permission="finance.read", group="Overview", order=10),
        ],
        migrations=BI_AI_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        is_core_bundle=True,
    )
