from __future__ import annotations

from typing import Any, Dict

from packages.contracts import events_schema
from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.qms.inspections import JOB_CARD_QC_REQUESTED
from packages.modules.qms.migrations import QMS_MIGRATIONS
from packages.modules.qms.routes import register_routes
from packages.modules.qms.service import QualityService


def _register_services(services: Dict[str, Any]) -> None:
    svc = QualityService(services)
    services["qms"] = svc
    events = services["events"]
    events.subscribe(events_schema.PROCUREMENT_GRN_RECEIVED, svc.on_goods_received)
    events.subscribe(JOB_CARD_QC_REQUESTED, svc.on_job_card_ready)
    events.subscribe(events_schema.INVENTORY_STOCK_MOVED, svc.on_stock_moved)
    events.subscribe(events_schema.SALES_ORDER_CONFIRMED, svc.on_order_confirmed)
    events.subscribe(events_schema.SALES_DELIVERY_DISPATCHED, svc.on_dispatched)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="qms",
        name="Quality Management",
        version="1.0.0",
        db_prefix="qms_",
        description="Inspection templates, quality gates, quarantine, NCR & CAPA, complaints, certificates & calibration",
        # Procurement, sales and manufacturing are optional: their gates stay quiet without them.
        dependencies=["finance", "inventory"],
        permissions=[
            "qms.read",
            "qms.write",    # templates and records
            "qms.inspect",  # readings, accept or reject, report a problem
            "qms.approve",  # waive an inspection, settle an NCR, close a CAPA, issue certificates
        ],
        nav_items=[
            NavItem(id="qms", label="Quality", icon="check", route="#/module/qms", permission="qms.read", group="Operations", order=65),
        ],
        migrations=QMS_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/qms/ui.js",
    )
