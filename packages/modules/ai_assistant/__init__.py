from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.ai_assistant.migrations import AI_MIGRATIONS
from packages.modules.ai_assistant.routes import register_routes
from packages.modules.ai_assistant.service import AssistantService


def _register_services(services: Dict[str, Any]) -> None:
    services["ai"] = AssistantService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="ai_assistant",
        name="AI Assistant & Research",
        version="1.0.0",
        db_prefix="ai_",
        description="Market research on the public web with sources, through the company's own AI account",
        dependencies=["dms_portals"],
        # Who may use it is chosen by role on the settings screen, so the routes check that and not a permission.
        permissions=[],
        nav_items=[NavItem(id="assistant", label="AI and research", icon="search", route="#/module/assistant", permission="", group="Overview", order=12)],
        migrations=AI_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/ai_assistant/ui.js",
    )
