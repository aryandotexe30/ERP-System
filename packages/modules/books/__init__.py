from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.books.bank import BankService
from packages.modules.books.gst import GstReturns
from packages.modules.books.ledger import LedgerReports
from packages.modules.books.migrations import MIGRATIONS
from packages.modules.books.routes import register_routes


def _register_services(services: Dict[str, Any]) -> None:
    services["books"] = LedgerReports(services)
    services["gst_returns"] = GstReturns(services)
    services["bank_matching"] = BankService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="books",
        name="Books and Tax",
        version="1.0.0",
        db_prefix="books_",
        description="Balance sheet, cash flow, day book, account ledgers, GST return files and bank matching",
        dependencies=["finance", "inventory", "procurement", "sales", "reports", "documents"],
        nav_items=[NavItem(id="books", label="Books & Tax", icon="folder", route="#/module/books", permission="finance.read", group="Core ERP", order=21)],
        migrations=MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/books/ui.js",
        is_core_bundle=True,
    )
