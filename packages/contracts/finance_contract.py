from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


class FinanceContract(ABC):
    """Frozen interface used by Inventory, Procurement, Sales, HRMS, Projects, Manufacturing & Fleet."""

    @abstractmethod
    def ensure_default_coa(self, tenant_id: str, company_id: str) -> Dict[str, str]:
        """Seed standard MSME Chart of Accounts if missing. Returns {code: account_id}."""

    @abstractmethod
    def create_account(
        self,
        tenant_id: str,
        company_id: str,
        code: str,
        name: str,
        account_type: str,
        parent_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create a custom GL account (asset|liability|equity|revenue|cogs|expense)."""

    @abstractmethod
    def post_journal_entry(
        self,
        tenant_id: str,
        company_id: str,
        lines: List[Dict[str, Any]],
        description: str,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        entry_date: Optional[str] = None,
        actor_id: Optional[str] = None,
        auto_reverse_date: Optional[str] = None,
        currency: str = "INR",
        fx_rate: float = 1.0,
    ) -> Dict[str, Any]:
        """Post balanced double-entry journal. Each line: account_code, debit, credit, cost_center_id?, description?."""

    @abstractmethod
    def create_ar_invoice(
        self,
        tenant_id: str,
        company_id: str,
        customer_id: str,
        customer_name: str,
        lines: List[Dict[str, Any]],
        issue_date: Optional[str] = None,
        due_date: Optional[str] = None,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        actor_id: Optional[str] = None,
        currency: str = "INR",
        invoice_type: str = "tax_invoice",
        place_of_supply: Optional[str] = None,
        company_state: Optional[str] = None,
        customer_gstin: Optional[str] = None,
        auto_post: bool = True,
    ) -> Dict[str, Any]:
        """Create Accounts Receivable invoice and optionally post GL entry."""

    @abstractmethod
    def create_ap_bill(
        self,
        tenant_id: str,
        company_id: str,
        vendor_id: str,
        vendor_name: str,
        lines: List[Dict[str, Any]],
        bill_date: Optional[str] = None,
        due_date: Optional[str] = None,
        po_id: Optional[str] = None,
        grn_id: Optional[str] = None,
        vendor_invoice_no: Optional[str] = None,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        actor_id: Optional[str] = None,
        currency: str = "INR",
        tds_rate: float = 0.0,
        auto_post: bool = True,
    ) -> Dict[str, Any]:
        """Create Accounts Payable bill (supporting 2-way/3-way match refs) and post GL entry."""

    @abstractmethod
    def record_expense(
        self,
        tenant_id: str,
        company_id: str,
        expense_account_code: str,
        amount: float,
        description: str,
        paid_from_account_code: str = "1010",
        cost_center_id: Optional[str] = None,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record a direct expense entry (e.g. Fleet toll/fuel, HR reimbursement)."""

    @abstractmethod
    def use_credit(self, tenant_id: str, company_id: str, note_id: str, target_id: str, amount: Optional[float] = None, actor_id: str = "system") -> Dict[str, Any]:
        """Set a credit note against an invoice, or a debit note against a bill. All that fits is used when no amount is given."""

    @abstractmethod
    def get_account_balance(
        self,
        tenant_id: str,
        company_id: str,
        account_code: str,
    ) -> Dict[str, Any]:
        """Return debit, credit, and net balance for an account code."""

    @abstractmethod
    def get_cost_center_summary(
        self,
        tenant_id: str,
        company_id: str,
        cost_center_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return budget vs. actual expense/revenue per cost center."""

    @abstractmethod
    def get_customer_credit_status(
        self,
        tenant_id: str,
        company_id: str,
        customer_id: str,
        credit_limit: float = 0.0,
    ) -> Dict[str, Any]:
        """Return outstanding AR balance, overdue amount, and whether credit limit is breached."""
