from __future__ import annotations

from typing import Any, Dict

from packages.contracts import events_schema
from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.manufacturing.migrations import MANUFACTURING_MIGRATIONS
from packages.modules.manufacturing.routes import register_routes
from packages.modules.manufacturing.service import ManufacturingService


def _register_services(services: Dict[str, Any]) -> None:
    svc = ManufacturingService(services)
    services["manufacturing"] = svc
    events = services["events"]
    events.subscribe(events_schema.CORE_APPROVAL_DECIDED, svc.on_approval_decided)
    events.subscribe(events_schema.QMS_INSPECTION_PASSED, svc.on_inspection)
    events.subscribe(events_schema.QMS_INSPECTION_FAILED, svc.on_inspection)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="manufacturing",
        name="Manufacturing & Production",
        version="1.0.0",
        db_prefix="mfg_",
        description="BOMs & recipes, work orders, shop-floor job cards, costing, MRP & subcontracting",
        dependencies=["finance", "inventory", "procurement"],
        permissions=[
            "manufacturing.read",     # everything on screen, including costs
            "manufacturing.write",    # master data and work orders
            "manufacturing.execute",  # shop-floor kiosk only
            "manufacturing.approve",  # change notes and quality gates
        ],
        nav_items=[
            NavItem(id="manufacturing", label="Manufacturing", icon="factory", route="#/module/manufacturing",
                    permission="manufacturing.read", group="Operations", order=60),
            NavItem(id="manufacturing_kiosk", label="Shop Floor Kiosk", icon="tablet", route="#/module/manufacturing-kiosk",
                    permission="manufacturing.execute", group="Operations", order=61),
        ],
        migrations=MANUFACTURING_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/manufacturing/ui.js",
    )
