from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.books.assets import AssetService
from packages.modules.books.bank import BankService
from packages.modules.books.budgets import BudgetService
from packages.modules.books.closing import ClosingService
from packages.modules.books.gst import GstReturns
from packages.modules.books.gstr2b import Gstr2b
from packages.modules.books.ledger import LedgerReports
from packages.modules.books.migrations import MIGRATIONS
from packages.modules.books.regular import RegularEntries
from packages.modules.books.reverse import ReverseCharge
from packages.modules.books.routes import register_routes
from packages.modules.books.small import SmallSuppliers
from packages.modules.books.tds import TdsService


def _register_services(services: Dict[str, Any]) -> None:
    services["books"] = LedgerReports(services)
    services["gst_returns"] = GstReturns(services)
    services["reverse_charge"] = ReverseCharge(services)
    services["gstr2b"] = Gstr2b(services)
    services["bank_matching"] = BankService(services)
    services["tds"] = TdsService(services)
    services["assets"] = AssetService(services)
    services["budgets"] = BudgetService(services)
    services["regular"] = RegularEntries(services)
    services["small_suppliers"] = SmallSuppliers(services)
    services["closing"] = ClosingService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="books",
        name="Books and Tax",
        version="1.0.0",
        db_prefix="books_",
        description="Balance sheet, cash flow, day book, account ledgers, GST return files, GSTR-2B check, TDS, assets, expenses, regular entries, budgets, bank matching and closing the year",
        dependencies=["finance", "inventory", "procurement", "sales", "reports", "documents"],
        nav_items=[NavItem(id="books", label="Books & Tax", icon="folder", route="#/module/books", permission="finance.read", group="Core ERP", order=21)],
        migrations=MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/books/ui.js",
        is_core_bundle=True,
    )
