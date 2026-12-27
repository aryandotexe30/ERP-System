from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.projects.migrations import PROJECTS_MIGRATIONS
from packages.modules.projects.routes import register_routes
from packages.modules.projects.service import ProjectsService


def _register_services(services: Dict[str, Any]) -> None:
    services["projects"] = ProjectsService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="projects",
        name="Projects",
        version="1.0.0",
        db_prefix="proj_",
        description="Project plans, team hours, materials, invoicing and live profit for each project",
        # Sales, procurement and HR are optional: customers, suppliers and employees come from them when installed.
        dependencies=["finance", "inventory"],
        permissions=[
            "projects.read",
            "projects.write",    # plan projects, record materials and expenses
            "projects.time",     # record one's own hours
            "projects.approve",  # approve hours, see costs and profit
            "projects.bill",     # invoice customers
        ],
        nav_items=[
            NavItem(id="projects", label="Projects", icon="tasks", route="#/module/projects", permission="projects.read", group="Operations", order=68),
        ],
        migrations=PROJECTS_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/projects/ui.js",
    )
