from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.procurement.migrations import PROCUREMENT_MIGRATIONS
from packages.modules.procurement.routes import register_routes
from packages.modules.procurement.service import ProcurementService


def _register_services(services: Dict[str, Any]) -> None:
    services["procurement"] = ProcurementService(
        db=services["db"],
        events=services["events"],
        audit=services["audit"],
        custom_fields=services["custom_fields"],
        approvals=services["approvals"],
        finance=services["finance"],
        inventory=services["inventory"],
        auth=services["auth"],
    )


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="procurement",
        name="Procurement & SCM",
        version="1.0.0",
        db_prefix="proc_",
        description="Vendors, KYC, scorecards, requisitions, RFQs, POs, GRN, 3-way match AP & landed cost allocation",
        dependencies=["finance", "inventory"],
        permissions=["procurement.read", "procurement.write", "procurement.approve"],
        nav_items=[
            NavItem(id="procurement", label="Procurement & SCM", icon="truck", route="#/procurement", permission="procurement.read", group="Core ERP", order=40),
        ],
        migrations=PROCUREMENT_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        is_core_bundle=True,
    )
