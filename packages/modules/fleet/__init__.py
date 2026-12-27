from __future__ import annotations

from typing import Any, Dict

from packages.contracts import events_schema
from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.fleet.migrations import FLEET_MIGRATIONS
from packages.modules.fleet.routes import register_routes
from packages.modules.fleet.service import FleetService


def _register_services(services: Dict[str, Any]) -> None:
    svc = FleetService(services)
    services["fleet"] = svc
    services["events"].subscribe(events_schema.SALES_DELIVERY_DISPATCHED, svc.on_dispatched)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="fleet",
        name="Fleet & Transport",
        version="1.0.0",
        db_prefix="fleet_",
        description="Vehicles, drivers, trips, fuel, tolls, maintenance & papers that expire",
        # Sales and procurement are optional: they add deliveries to send, customers to bill and suppliers to owe.
        dependencies=["finance"],
        permissions=[
            "fleet.read",
            "fleet.write",    # vehicles, drivers, trips, costs and papers
            "fleet.approve",  # settle, bill, take back a cost, correct an odometer, send out with an expired paper
            "fleet.drive",    # a driver's own trips only
        ],
        nav_items=[
            NavItem(id="fleet", label="Vehicles & trips", icon="truck", route="#/module/fleet", permission="fleet.read", group="Operations", order=75),
            NavItem(id="fleet_driver", label="My trips", icon="tablet", route="#/module/fleet_driver", permission="fleet.drive", group="Operations", order=76),
        ],
        migrations=FLEET_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/fleet/ui.js",
    )
