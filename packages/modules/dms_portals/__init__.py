from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.dms_portals import channels
from packages.modules.dms_portals.migrations import DMS_MIGRATIONS
from packages.modules.dms_portals.routes import register_routes
from packages.modules.dms_portals.service import DocumentsPortalsService


def _register_services(services: Dict[str, Any]) -> None:
    svc = DocumentsPortalsService(services)
    services["dms"] = svc
    services["notifications"] = svc
    svc.subscribe(services["events"])
    if any(channels.connected(c) for c in channels.SETUP) or svc.db.fetchone("SELECT id FROM dms_mail_accounts LIMIT 1"):
        svc.start_sending()


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="dms_portals",
        name="Documents & Portals",
        version="1.0.0",
        db_prefix="dms_",
        description="Documents with versions and search, comments & mentions, notices, customer & supplier portals",
        # Sales, procurement, finance and support are optional: what needs them stays empty without them.
        dependencies=["finance", "inventory"],
        permissions=[
            "dms.read",    # the document library
            "dms.write",   # add and change documents
            "dms.portal",  # portal logins, what comes in through the portals, sharing documents outside
            "dms.admin",   # who may open a folder, wording of notices, switching portals on and off
        ],
        nav_items=[
            NavItem(id="inbox", label="Inbox", icon="chat", route="#/module/inbox", permission="", group="Overview", order=11),
            NavItem(id="documents", label="Documents", icon="folder", route="#/module/documents", permission="dms.read", group="Operations", order=92),
            NavItem(id="portals", label="Portals", icon="users", route="#/module/portals", permission="dms.portal", group="Operations", order=94),
        ],
        migrations=DMS_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/dms_portals/ui.js",
    )
