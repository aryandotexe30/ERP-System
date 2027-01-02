from __future__ import annotations

from typing import Any, Dict

from packages.contracts import events_schema
from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.support_cmms.migrations import CMMS_MIGRATIONS
from packages.modules.support_cmms.routes import register_routes
from packages.modules.support_cmms.service import SupportService


def _register_services(services: Dict[str, Any]) -> None:
    svc = SupportService(services)
    services["cmms"] = svc
    services["events"].subscribe(events_schema.SALES_DELIVERY_DISPATCHED, svc.on_delivered)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="support_cmms",
        name="Support & Maintenance",
        version="1.0.0",
        db_prefix="cmms_",
        description="Helpdesk with service promises, equipment & warranty, maintenance contracts, preventive and predictive maintenance, field service",
        # Sales (customers) and Manufacturing (shop-floor machines) are used when they are installed.
        dependencies=["finance", "inventory"],
        permissions=[
            "cmms.read",
            "cmms.ticket",   # log and answer tickets, write articles, open jobs
            "cmms.work",     # do jobs: check in, parts, readings, sign-off
            "cmms.write",    # equipment, contracts, schedules, planning, settings; also shows costs
            "cmms.approve",  # activate, cancel and bill contracts, close and bill jobs
            "cmms.intake",   # for the API key of a mailbox or chat connection
        ],
        nav_items=[
            NavItem(id="support_cmms", label="Service", icon="wrench", route="#/module/support_cmms", permission="cmms.read", group="Operations", order=70),
        ],
        migrations=CMMS_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/support_cmms/ui.js",
    )
