from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional

from packages.modules.dms_portals.common import Actor, DmsBase, text


class RecordType(NamedTuple):
    label: str
    table: str
    number: str      # column with the number or code people know it by
    name: str        # column with a name to show next to it, or empty
    permission: str  # needed to see the record, its comments and its attachments
    link: str        # address of its screen, {no} is replaced by the number


BUILT_IN: Dict[str, RecordType] = {
    "sales_order": RecordType("Sales order", "sales_orders", "order_no", "customer_name", "sales.read", "#/sales/orders?q={no}"),
    "quotation": RecordType("Quotation", "sales_quotations", "quote_no", "customer_name", "sales.read", "#/sales/quotes?q={no}"),
    "customer": RecordType("Customer", "sales_customers", "code", "name", "sales.read", "#/sales/customers?q={no}"),
    "lead": RecordType("Enquiry", "sales_leads", "name", "company_name", "sales.read", "#/sales/enquiries?q={no}"),
    "invoice": RecordType("Invoice", "fin_ar_invoices", "invoice_no", "customer_name", "finance.read", "#/finance/invoices?q={no}"),
    "bill": RecordType("Supplier bill", "fin_ap_bills", "bill_no", "vendor_name", "finance.read", "#/finance/bills?q={no}"),
    "purchase_order": RecordType("Purchase order", "proc_purchase_orders", "po_no", "vendor_name", "procurement.read", "#/procurement/orders?q={no}"),
    "rfq": RecordType("Price request", "proc_rfqs", "rfq_no", "title", "procurement.read", "#/module/portals/prices"),
    "supplier": RecordType("Supplier", "proc_vendors", "code", "name", "procurement.read", "#/procurement/suppliers?q={no}"),
    "item": RecordType("Item", "inv_items", "sku", "name", "inventory.read", "#/inventory/items?q={no}"),
    "work_order": RecordType("Work order", "mfg_work_orders", "wo_no", "", "manufacturing.read", "#/module/manufacturing"),
    "project": RecordType("Project", "proj_projects", "project_no", "name", "projects.read", "#/module/projects"),
    "vehicle": RecordType("Vehicle", "fleet_vehicles", "reg_no", "model", "fleet.read", "#/module/fleet"),
    "employee": RecordType("Employee", "hrms_employees", "employee_no", "full_name", "hrms.write", "#/module/hrms"),
    "ncr": RecordType("Quality problem", "qms_ncrs", "ncr_no", "", "qms.read", "#/module/qms"),
}


class RecordsMixin(DmsBase):
    """Which records of other modules can carry comments and documents, and who may see them."""

    def __init__(self, services: Dict[str, Any]) -> None:
        super().__init__(services)
        self._types = dict(BUILT_IN)

    def register_record_type(self, key: str, label: str, table: str, number: str, name: str = "", permission: str = "", link: str = "") -> None:
        """For other modules. The table needs id, tenant_id and company_id."""
        if not permission:
            raise ValueError("A record type needs the permission that lets someone see it")
        self._types[key] = RecordType(label, table, number, name, permission, link)

    def record_types(self, who: Actor) -> List[Dict[str, str]]:
        return [{"type": k, "label": t.label} for k, t in self._types.items() if self.has_table(t.table) and who.can(t.permission)]

    def _type(self, who: Actor, key: Any) -> RecordType:
        kind = self._types.get(text(key))
        if not kind or not self.has_table(kind.table):
            raise ValueError("Unknown kind of record")
        who.need(kind.permission)
        return kind

    @staticmethod
    def _describe(key: str, kind: RecordType, row: Dict[str, Any]) -> Dict[str, Any]:
        no = str(row[kind.number])
        return {"type": key, "id": row["id"], "label": kind.label, "number": no, "name": str(row[kind.name] or "") if kind.name else "", "link": kind.link.replace("{no}", no)}

    def record(self, tid: str, cid: str, who: Actor, key: Any, record_id: Any) -> Dict[str, Any]:
        """One record this person may see, or an error."""
        kind = self._type(who, key)
        return self._describe(text(key), kind, self._get(kind.table, tid, cid, record_id, kind.label))

    def find_records(self, tid: str, cid: str, who: Actor, key: Any, query: str = "") -> List[Dict[str, Any]]:
        kind = self._type(who, key)
        columns = [c for c in (kind.number, kind.name) if c]
        clause, params = like_all(columns, query)
        rows = self.db.fetchall(f"SELECT * FROM {kind.table} WHERE tenant_id = ? AND company_id = ?{clause} ORDER BY created_at DESC LIMIT 25", [tid, cid, *params])
        return [self._describe(text(key), kind, r) for r in rows]

    def _seen_record(self, tid: str, cid: str, who: Actor, key: str, record_id: str) -> Optional[Dict[str, Any]]:
        try:
            return self.record(tid, cid, who, key, record_id)
        except (KeyError, ValueError, PermissionError):
            return None


def like_all(columns: List[str], query: str) -> Any:
    """A condition that every word of the query appears in at least one column."""
    clause, params = "", []
    for word in text(query).lower().split()[:8]:
        pattern = "%" + word.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        clause += " AND (" + " OR ".join(f"LOWER({c}) LIKE ? ESCAPE '!'" for c in columns) + ")"
        params += [pattern] * len(columns)
    return clause, params
