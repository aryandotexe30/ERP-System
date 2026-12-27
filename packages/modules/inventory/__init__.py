from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.inventory.migrations import INVENTORY_MIGRATIONS
from packages.modules.inventory.routes import register_routes
from packages.modules.inventory.service import InventoryService


def _register_services(services: Dict[str, Any]) -> None:
    services["inventory"] = InventoryService(
        db=services["db"],
        events=services["events"],
        audit=services["audit"],
        custom_fields=services["custom_fields"],
        finance=services.get("finance"),
    )


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="inventory",
        name="Inventory & WMS",
        version="1.0.0",
        db_prefix="inv_",
        description="Item master, multi-warehouse/bin hierarchy, FIFO/LIFO/weighted avg ledger, batches/serials & cycle counts",
        dependencies=["finance"],
        permissions=["inventory.read", "inventory.write", "inventory.transfer"],
        nav_items=[
            NavItem(id="inventory", label="Inventory & WMS", icon="boxes", route="#/inventory", permission="inventory.read", group="Core ERP", order=30),
        ],
        migrations=INVENTORY_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        is_core_bundle=True,
    )
