from __future__ import annotations

from typing import Any, Callable, Dict

from packages.contracts import events_schema as ev
from packages.modules.dms_portals.comments import CommentsMixin
from packages.modules.dms_portals.common import text
from packages.modules.dms_portals.notifications import rupees


class ListenersMixin(CommentsMixin):
    """Turns events of other modules into notices."""

    def subscribe(self, events: Any) -> None:
        for name, handler in {
            ev.CORE_APPROVAL_REQUESTED: self._on_approval_requested, ev.CORE_APPROVAL_DECIDED: self._on_approval_decided, ev.INVENTORY_STOCK_LOW: self._on_stock_low,
            ev.QMS_INSPECTION_FAILED: self._on_quality_failed, ev.CMMS_TICKET_CREATED: self._on_ticket, ev.FINANCE_PAYMENT_RECORDED: self._on_payment,
            ev.SALES_ORDER_CONFIRMED: self._on_order, ev.PROCUREMENT_GRN_RECEIVED: self._on_goods, ev.SALES_DELIVERY_DISPATCHED: self._on_dispatch,
            ev.FINANCE_AR_INVOICE_CREATED: self._on_invoice, ev.NOTIFICATION_DISPATCH: self._on_dispatch_request,
        }.items():
            events.subscribe(name, self._listener(handler))

    def _listener(self, handler: Callable[[str, str, Dict[str, Any]], None]) -> Callable[[Dict[str, Any]], None]:
        def run(event: Dict[str, Any]) -> None:
            tid, data = event["tenant_id"], event["payload"] or {}
            handler(tid, data.get("company_id") or self.services["tenancy"].ensure_default_company(tid)["id"], data)
        return run

    def _on_approval_requested(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        rule = self._row("core_approval_rules", tid, id=d["rule_id"]) if d.get("rule_id") else None
        ids = None
        if rule and rule["approver_role"]:
            ids = [u["id"] for u in self.auth.list_users(tid) if {rule["approver_role"], "Admin"} & set(u["roles"])]
        self.notice(tid, cid, "approval_requested", {"summary": d["summary"], "amount": rupees(d["amount"])}, user_ids=ids, link="#/admin/approvals", ref_id=d["id"], skip=d["requested_by"])

    def _on_approval_decided(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        if d["status"] in ("approved", "rejected"):
            comment = d["actions"][-1]["comment"] if d.get("actions") else ""
            self.notice(tid, cid, "approval_decided", {"summary": d["summary"], "decision": d["status"], "comment": comment}, user_ids=[d["requested_by"]], ref_id=d["id"])

    def _on_stock_low(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        item = self._row("inv_items", tid, id=d["item_id"]) or {}
        self.notice(tid, item.get("company_id", cid), "stock_low", {"item": item.get("name", d["sku"]), "available": f"{float(d['available']):g}", "reorder_level": f"{float(d['reorder_level']):g}"},
                    link=f"#/inventory/items?q={d['sku']}", ref_id=d["item_id"])

    def _on_quality_failed(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        self.notice(tid, cid, "quality_failed", {"number": d.get("insp_no", ""), "rejected": f"{float(d.get('qty_rejected') or 0):g}"}, link="#/module/qms/inspections", ref_id=text(d.get("id")))

    def _on_ticket(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        self.notice(tid, cid, "ticket_created", {"subject": d.get("subject") or d.get("number") or d.get("ticket_no") or ""}, link="#/module/support_cmms", ref_id=text(d.get("id") or d.get("ticket_id")))

    def _on_payment(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        # Counter sales are paid on the spot and would drown everything else.
        invoice = self._row("fin_ar_invoices", tid, id=d["invoice_id"]) if d.get("invoice_id") else None
        if d["direction"] == "inbound" and d["status"] == "cleared" and not (invoice and invoice["ref_type"] == "pos"):
            party = invoice["customer_name"] if invoice else self._parties(tid, cid, "customer").get(d["party_id"], {}).get("name", "")
            self.notice(tid, cid, "payment_received", {"amount": rupees(d["amount"]), "party": party, "number": d["payment_no"]}, link="#/finance/invoices", ref_id=d["id"])

    def _on_order(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        self.notice(tid, cid, "order_confirmed", {"number": d["order_no"], "party": d["customer_name"], "amount": rupees(d["grand_total"])}, link=f"#/sales/orders?q={d['order_no']}", ref_id=d["id"])

    def _on_goods(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        self.notice(tid, cid, "goods_received", {"number": d["grn_no"]}, link="#/procurement/receipts", ref_id=d["id"])

    def _company_name(self, tid: str, cid: str) -> str:
        return (self.services["tenancy"].get_company(tid, cid) or {}).get("name", "")

    def _on_dispatch(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        sent = d["delivery"]
        cid = sent["company_id"]
        order = self._row("sales_orders", tid, id=sent["order_id"]) or {}
        party = self._parties(tid, cid, "customer").get(order.get("customer_id", ""), {})
        carrier = f"Sent with {sent['carrier']}{', ' + sent['tracking_no'] if sent['tracking_no'] else ''}." if sent["carrier"] else ""
        self.notice(tid, cid, "customer_dispatch", {"number": order.get("order_no", ""), "party": party.get("name", ""), "carrier": carrier, "company": self._company_name(tid, cid)}, party_email=party.get("email", ""))

    def _on_invoice(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        if d["invoice_type"] == "tax_invoice" and d["ref_type"] != "pos":
            email = self._parties(tid, cid, "customer").get(d["customer_id"], {}).get("email", "")
            self.notice(tid, cid, "customer_invoice", {"number": d["invoice_no"], "party": d["customer_name"], "amount": rupees(d["grand_total"]), "date": d["due_date"], "company": self._company_name(tid, cid)}, party_email=email)

    def _on_dispatch_request(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        self.dispatch(tid, d.get("channel", "in_app"), text(d.get("recipient")), text(d.get("subject")), text(d.get("body")), {"company_id": cid, **(d.get("metadata") or {})})
