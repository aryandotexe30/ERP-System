from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.core.utils import qty_float, round_money, round_qty, to_decimal, utc_now_iso

MAY_ASK = ("procurement.write", "inventory.write", "approvals.write")


class PurchaseRequestsMixin:
    """Purchase requests: staff ask, a manager decides, and the buyer turns the request into prices or an order.

    Stored as requisitions. The planner makes the same records, without an approval request behind them.
    """

    db: Any
    auth: Any
    audit: Any
    approvals: Any

    def _may(self, tenant_id: str, user_id: str, *permissions: str) -> bool:
        return self.auth is None or any(self.auth.has_permission(tenant_id, user_id, p) for p in permissions)

    # ── Asking ────────────────────────────────────────────────────────────
    def ask_for_items(self, tenant_id: str, company_id: str, user_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        if not self._may(tenant_id, user_id, *MAY_ASK):
            raise PermissionError("You can look at purchase requests but not make one")
        items = self._asked_items(tenant_id, company_id, data.get("items"))
        needed_by = str(data.get("needed_by") or "").strip() or None
        if needed_by:
            try:
                needed_by = dt.date.fromisoformat(needed_by).isoformat()
            except ValueError:
                raise ValueError("Needed by must be a date") from None
            if needed_by < dt.date.today().isoformat():
                raise ValueError("The date you need it by has passed")
        with self.db.transaction(tenant_id):
            req = self.create_requisition(tenant_id, company_id, [{k: i[k] for k in ("item_id", "qty", "note")} for i in items], user_id, str(data.get("department") or "").strip()[:80])  # type: ignore[attr-defined]
            self.db.execute("UPDATE proc_requisitions SET note = ?, needed_by = ? WHERE tenant_id = ? AND id = ?", (str(data.get("note") or "").strip()[:500], needed_by, tenant_id, req["id"]))
            self.audit.log(tenant_id, user_id, "procurement.requisition_created", "purchase_request", req["id"], new_values={"req_no": req["req_no"]})
            if self._may(tenant_id, user_id, "approvals.write"):  # an approver needs no second person for their own
                self._set_decision(tenant_id, req["id"], "approved", user_id, "")
            else:
                more = f" and {len(items) - 1} more" if len(items) > 1 else ""
                cost = sum((round_money(to_decimal(i["qty"]) * i["cost"]) for i in items), Decimal(0))
                approval = self.approvals.request_approval(tenant_id, "purchase_request", req["id"], user_id, amount=float(cost), summary=f"{req['req_no']}: {_qty_text(items[0])} {items[0]['name']}{more}")
                self.db.execute("UPDATE proc_requisitions SET approval_request_id = ? WHERE tenant_id = ? AND id = ?", (approval["id"], tenant_id, req["id"]))
        return self.purchase_request(tenant_id, company_id, req["id"])

    def _asked_items(self, tenant_id: str, company_id: str, raw: Any) -> List[Dict[str, Any]]:
        if not isinstance(raw, list) or not raw or not all(isinstance(line, dict) for line in raw):
            raise ValueError("Add at least one item")
        if len(raw) > 100:
            raise ValueError("A request can have up to 100 items")
        out: Dict[str, Dict[str, Any]] = {}
        for line in raw:
            item = self.db.fetchone("SELECT * FROM inv_items WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, str(line.get("item_id") or "")))
            if not item:
                raise KeyError("Item not found")
            if not int(item["is_active"]):
                raise ValueError(f"{item['name']} is switched off and can't be ordered")
            try:
                qty = round_qty(line.get("qty") or 0)
            except (ArithmeticError, ValueError, TypeError):
                raise ValueError("Quantity must be a number") from None
            if not qty.is_finite() or qty <= 0:
                raise ValueError("Quantity must be more than zero")
            note = str(line.get("note") or "").strip()[:200]
            row = out.setdefault(item["id"], {"item_id": item["id"], "name": item["name"], "uom": item["uom"], "cost": to_decimal(item["standard_cost"]), "qty": 0.0, "note": ""})
            row["qty"] = qty_float(to_decimal(row["qty"]) + qty)
            row["note"] = ". ".join(n for n in (row["note"], note) if n)
        return list(out.values())

    # ── Deciding ──────────────────────────────────────────────────────────
    def decide_requisition(self, tenant_id: str, company_id: str, req_id: str, user_id: str, decision: str, reason: str = "") -> Dict[str, Any]:
        reason = str(reason or "").strip()[:500]
        if decision not in ("approved", "rejected"):
            raise ValueError("Approve or reject the request")
        if decision == "rejected" and not reason:
            raise ValueError("Say why, so they know what to do next")
        with self.db.transaction(tenant_id):
            req = self._open_requisition(tenant_id, company_id, req_id)
            if req["approval_request_id"]:
                # Goes through the same approval as from the Approvals screen. _request_decided does the rest.
                self.approvals.decide(tenant_id, req["approval_request_id"], user_id, decision, reason)
            else:
                self._set_decision(tenant_id, req_id, decision, user_id, reason)
                self.audit.log(tenant_id, user_id, f"procurement.requisition_{decision}", "purchase_request", req_id, new_values={"reason": reason})
        return self.purchase_request(tenant_id, company_id, req_id)

    def _request_decided(self, tenant_id: str, request: Dict[str, Any]) -> None:
        row = self.db.fetchone("SELECT status FROM proc_requisitions WHERE tenant_id = ? AND id = ? AND approval_request_id = ?", (tenant_id, request["entity_id"], request["id"]))
        if row and row["status"] == "open" and request["status"] in ("approved", "rejected"):
            last = (request.get("actions") or [{}])[-1]
            self._set_decision(tenant_id, request["entity_id"], request["status"], last.get("approver_id"), last.get("comment") or "")

    def withdraw_requisition(self, tenant_id: str, company_id: str, req_id: str, user_id: str) -> Dict[str, Any]:
        """The person who asked no longer needs it."""
        with self.db.transaction(tenant_id):
            req = self._open_requisition(tenant_id, company_id, req_id)
            if req["requested_by"] != user_id:
                raise PermissionError("Only the person who asked can withdraw a request")
            self.cancel_requisition(tenant_id, company_id, req_id, "Withdrawn", user_id)  # type: ignore[attr-defined]
        return self.purchase_request(tenant_id, company_id, req_id)

    def finish_requisition(self, tenant_id: str, company_id: str, req_id: str, user_id: str) -> Dict[str, Any]:
        """Part of it was ordered and the rest is not needed any more."""
        with self.db.transaction(tenant_id):
            self.approved_requisition(tenant_id, company_id, req_id)
            if not self.purchase_request(tenant_id, company_id, req_id)["orders"]:
                raise ValueError("Nothing has been ordered for this request yet")
            self.db.execute("UPDATE proc_requisitions SET status = 'converted' WHERE tenant_id = ? AND id = ?", (tenant_id, req_id))
            self.audit.log(tenant_id, user_id, "procurement.requisition_finished", "purchase_request", req_id)
        return self.purchase_request(tenant_id, company_id, req_id)

    def _own_requisition(self, tenant_id: str, company_id: str, req_id: str) -> Dict[str, Any]:
        self.db.lock_row("proc_requisitions", tenant_id, req_id)
        req = self.get_requisition(tenant_id, req_id)  # type: ignore[attr-defined]
        if req["company_id"] != company_id:
            raise KeyError("Purchase request not found")
        return req

    def _open_requisition(self, tenant_id: str, company_id: str, req_id: str) -> Dict[str, Any]:
        req = self._own_requisition(tenant_id, company_id, req_id)
        if req["status"] != "open":
            raise ValueError(f"{req['req_no']} has already been decided")
        return req

    def approved_requisition(self, tenant_id: str, company_id: str, req_id: str) -> Dict[str, Any]:
        """The request, if it may be bought now."""
        with self.db.transaction(tenant_id):
            req = self._own_requisition(tenant_id, company_id, str(req_id))
        if req["status"] != "approved":
            raise ValueError(f"{req['req_no']} " + {"open": "must be approved first", "converted": "is already ordered"}.get(req["status"], "was not approved"))
        return req

    def check_chosen_supplier(self, tenant_id: str, company_id: str, rfq_id: str, vendor_id: str) -> None:
        """An order that follows a price request goes to the supplier chosen there, once."""
        rfq = self.db.fetchone("SELECT * FROM proc_rfqs WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, rfq_id))
        if not rfq:
            raise KeyError("Price request not found")
        if rfq["status"] != "awarded" or rfq["awarded_vendor_id"] != vendor_id:
            raise ValueError(f"Order from the supplier chosen in {rfq['rfq_no']}")
        made = self.order_from_prices(tenant_id, rfq_id)
        if made:
            raise ValueError(f"{rfq['rfq_no']} is already ordered on {made['po_no']}")

    def order_from_prices(self, tenant_id: str, rfq_id: str) -> Optional[Dict[str, Any]]:
        return self.db.fetchone("SELECT id, po_no FROM proc_purchase_orders WHERE tenant_id = ? AND rfq_id = ? AND status NOT IN ('cancelled', 'rejected')", (tenant_id, rfq_id))

    def _set_decision(self, tenant_id: str, req_id: str, status: str, user_id: Optional[str], reason: str) -> None:
        self.db.execute("UPDATE proc_requisitions SET status = ?, decided_by = ?, decided_at = ?, decision_note = ? WHERE tenant_id = ? AND id = ?", (status, user_id, utc_now_iso(), reason, tenant_id, req_id))

    def _drop_approval(self, tenant_id: str, req: Dict[str, Any]) -> None:
        """Nobody needs to approve a request that was withdrawn."""
        self.db.execute("UPDATE core_approval_requests SET status = 'rejected', updated_at = ? WHERE tenant_id = ? AND id = ? AND status = 'pending'", (utc_now_iso(), tenant_id, req["approval_request_id"]))

    def _refresh_requisitions_of(self, tenant_id: str, po_id: str) -> None:
        for row in self.db.fetchall("SELECT DISTINCT requisition_id FROM proc_po_lines WHERE tenant_id = ? AND po_id = ? AND requisition_id IS NOT NULL", (tenant_id, po_id)):
            self._refresh_requisition_status(tenant_id, row["requisition_id"])  # type: ignore[attr-defined]

    # ── Reading ───────────────────────────────────────────────────────────
    def purchase_request(self, tenant_id: str, company_id: str, req_id: str) -> Dict[str, Any]:
        found = next((r for r in self.purchase_requests(tenant_id, company_id) if r["id"] == req_id), None)
        if not found:
            raise KeyError("Purchase request not found")
        return found

    def purchase_requests(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        """Every request with its item names, what is still to be ordered, and the orders and price requests made from it."""
        k = (tenant_id, company_id)
        items = {i["id"]: i for i in self.db.fetchall("SELECT id, name, sku, uom, standard_cost, tax_rate FROM inv_items WHERE tenant_id = ? AND company_id = ?", k)}
        people = {u["id"]: u["full_name"] for u in self.db.fetchall("SELECT id, full_name FROM core_users WHERE tenant_id = ?", (tenant_id,))}
        bought: Dict[str, List[Dict[str, Any]]] = {}
        for line in self.db.fetchall(
            "SELECT l.requisition_id, l.item_id, l.qty, po.id, po.po_no, po.status, po.vendor_name FROM proc_po_lines l JOIN proc_purchase_orders po ON po.id = l.po_id AND po.tenant_id = l.tenant_id "
            "WHERE l.tenant_id = ? AND po.company_id = ? AND l.requisition_id IS NOT NULL AND po.status NOT IN ('cancelled', 'rejected') ORDER BY po.created_at", k):
            bought.setdefault(line["requisition_id"], []).append(line)
        asked: Dict[str, List[Dict[str, Any]]] = {}
        for rfq in self.db.fetchall("SELECT id, rfq_no, status, requisition_id FROM proc_rfqs WHERE tenant_id = ? AND company_id = ? AND requisition_id IS NOT NULL ORDER BY created_at", k):
            asked.setdefault(rfq["requisition_id"], []).append({f: rfq[f] for f in ("id", "rfq_no", "status")})
        out = []
        for req in self.list_requisitions(tenant_id, company_id):  # type: ignore[attr-defined]
            lines: Dict[str, Dict[str, Any]] = {}
            for need in req["items"]:
                item = items.get(need.get("item_id")) or {}
                line = lines.setdefault(str(need.get("item_id")), {
                    "item_id": need.get("item_id"), "name": item.get("name") or need.get("description") or need.get("sku") or "Removed item", "uom": item.get("uom", ""), "note": need.get("note", ""),
                    "cost": float(item.get("standard_cost") or 0), "tax_rate": float(item.get("tax_rate") or 0), "qty": 0.0, "ordered": 0.0})
                line["qty"] = qty_float(to_decimal(line["qty"]) + to_decimal(need.get("qty") or 0))
            orders = {}
            for b in bought.get(req["id"], []):
                orders[b["id"]] = {f: b[f] for f in ("id", "po_no", "status", "vendor_name")}
                if b["item_id"] in lines:
                    lines[b["item_id"]]["ordered"] = qty_float(to_decimal(lines[b["item_id"]]["ordered"]) + to_decimal(b["qty"]))
            for line in lines.values():
                line["left"] = max(0.0, qty_float(to_decimal(line["qty"]) - to_decimal(line["ordered"])))
            out.append({**req, "items": list(lines.values()), "orders": list(orders.values()), "price_requests": asked.get(req["id"], []),
                        "asked_by": people.get(req["requested_by"], ""), "decided_by_name": people.get(req["decided_by"], ""), "estimate": float(sum((round_money(to_decimal(ln["qty"]) * to_decimal(ln["cost"])) for ln in lines.values()), Decimal(0)))})
        return out


def _qty_text(item: Dict[str, Any]) -> str:
    return f"{item['qty']:g} {item['uom']}"
