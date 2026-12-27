from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


class InventoryContract(ABC):
    """Frozen interface used by Sales, Procurement, Manufacturing, QMS, Projects & CMMS."""

    @abstractmethod
    def record_stock_movement(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: str,
        qty_delta: float,
        unit_cost: Optional[float] = None,
        movement_type: str = "adjustment",
        batch_no: Optional[str] = None,
        serial_no: Optional[str] = None,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        bin_id: Optional[str] = None,
        actor_id: Optional[str] = None,
        expiry_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Append stock ledger entry and update valuation (FIFO/LIFO/Weighted Avg/Standard)."""

    @abstractmethod
    def reserve_stock(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: str,
        qty: float,
        ref_type: str,
        ref_id: str,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Reserve Available-to-Promise (ATP) stock for a sales order or work order."""

    @abstractmethod
    def release_reservation(
        self,
        tenant_id: str,
        reservation_id: str,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Release an existing stock reservation."""

    @abstractmethod
    def get_stock_balance(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: Optional[str] = None,
        include_quarantine: bool = False,
    ) -> Dict[str, Any]:
        """Return on_hand, reserved, available (ATP), and valued stock amount."""

    @abstractmethod
    def quarantine_batch(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        batch_no: str,
        reason: str,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Mark a batch as quarantined (used by QMS on failed inspection)."""

    @abstractmethod
    def release_batch(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        batch_no: str,
        reason: str,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Release a quarantined batch back to active status and record audit trail."""

    @abstractmethod
    def get_batch_balances(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return on-hand quantity and status per batch for an item and optional warehouse."""

    @abstractmethod
    def list_warehouses(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        """Return all warehouses for a tenant and company."""

    @abstractmethod
    def create_warehouse(
        self,
        tenant_id: str,
        company_id: str,
        code: str,
        name: str,
        warehouse_type: str = "standard",
        city: str = "",
        branch_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create a warehouse record."""

    @abstractmethod
    def convert_uom(self, tenant_id: str, qty: float, from_uom: str, to_uom: str) -> float:
        """Convert quantity between two configured units of measure."""

    @abstractmethod
    def get_item(self, tenant_id: str, item_id: str) -> Optional[Dict[str, Any]]:
        """Fetch item master record by id or SKU."""

    @abstractmethod
    def get_low_stock_items(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        """Return items whose available quantity is at or below reorder_level."""
