from __future__ import annotations

from typing import Any, Dict

from packages.contracts import events_schema
from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.po_automation.migrations import POA_MIGRATIONS
from packages.modules.po_automation.routes import register_routes
from packages.modules.po_automation.service import PoAutomationService


def _register_services(services: Dict[str, Any]) -> None:
    svc = PoAutomationService(services)
    services["po_automation"] = svc
    if services.get("dms"):
        services["dms"].mail_readers.append(svc.from_mail)
        services["dms"].register_record_type("customer_po", "Customer order", "poa_orders", "ref_no", "customer_name", "sales.read", "#/module/po_automation/incoming?q={no}")
    services["events"].subscribe(events_schema.MFG_WORK_ORDER_COMPLETED, svc.on_goods_in)
    services["events"].subscribe(events_schema.PROCUREMENT_GRN_RECEIVED, svc.on_goods_in)
    services["events"].subscribe(events_schema.PROCUREMENT_PO_APPROVED, svc.on_po_approved)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="po_automation",
        name="Customer orders",
        version="1.0.0",
        db_prefix="poa_",
        description="Reads customers' purchase orders, plans them within real stock and capacity, and sets everything up",
        dependencies=["sales_crm_pos", "inventory", "procurement", "manufacturing", "reports"],
        permissions=[
            "po_automation.limits",  # what may go ahead without a person, and keys for other programs
            "po_automation.send",    # hand in an order from another program
        ],
        nav_items=[NavItem(id="po_automation", label="Customer orders", icon="tasks", route="#/module/po_automation", permission="sales.read", group="Core ERP", order=49)],
        migrations=POA_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/po_automation/ui.js",
    )
