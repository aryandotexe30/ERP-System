from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.sales_crm_pos.migrations import SALES_CRM_POS_MIGRATIONS
from packages.modules.sales_crm_pos.routes import register_routes
from packages.modules.sales_crm_pos.service import SalesCRMPOSService


def _register_services(services: Dict[str, Any]) -> None:
    services["sales"] = SalesCRMPOSService(
        db=services["db"],
        events=services["events"],
        audit=services["audit"],
        custom_fields=services["custom_fields"],
        approvals=services["approvals"],
        finance=services["finance"],
        inventory=services["inventory"],
        services=services,
    )


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="sales_crm_pos",
        name="Sales, CRM & POS",
        version="1.0.0",
        db_prefix="sales_",
        description="Lead-to-cash CRM, multi-tier pricing, quotations, sales orders, deliveries, RMAs & offline-first POS",
        dependencies=["finance", "inventory"],
        permissions=["sales.read", "sales.write", "crm.write", "pos.sell"],
        nav_items=[
            NavItem(id="sales", label="Sales, CRM & POS", icon="shopping-cart", route="#/sales", permission="sales.read", group="Core ERP", order=50),
        ],
        migrations=SALES_CRM_POS_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        is_core_bundle=True,
    )
