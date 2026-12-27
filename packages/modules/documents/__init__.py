from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest
from packages.modules.documents.routes import register_routes
from packages.modules.documents.service import DocumentsService


def _register_services(services: Dict[str, Any]) -> None:
    services["documents"] = DocumentsService(services["db"], services["tenancy"], services["audit"])


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="documents",
        name="Printed Documents",
        version="1.0.0",
        db_prefix="docs_",
        description="GST invoices, quotations, challans, purchase orders, receipts & the company details printed on them",
        dependencies=["finance", "inventory", "procurement", "sales"],
        register_routes=register_routes,
        register_services=_register_services,
        is_core_bundle=True,
    )
