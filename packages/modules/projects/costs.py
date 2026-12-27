from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List

from packages.modules.projects.common import (
    ACC_BANK, ACC_CASH, ACC_INPUT_GST, ACC_INVENTORY, ACC_PROJECT_COST, HUNDRED, ZERO, choice, flag, iso_date, money, number, percent, present,
    required, round_money, round_qty, text, to_decimal, today_iso,
)
from packages.modules.projects.timesheets import TimesheetsMixin

PAID_FROM = {"bank": ACC_BANK, "cash": ACC_CASH}


class CostsMixin(TimesheetsMixin):
    """Materials from stock and money spent on a project. Each one is posted to the ledger when it is recorded."""

    def _with_markup(self, project: Dict[str, Any], cost: Decimal) -> Decimal:
        return round_money(cost * (HUNDRED + to_decimal(project["markup_pct"])) / HUNDRED)

    def _charge(self, project: Dict[str, Any], data: Dict[str, Any], usual: Decimal) -> Dict[str, Any]:
        billable = 0 if project["billing_method"] == "non_billable" else flag(data.get("is_billable"))
        rate = money(data["bill_rate"], "Charge to customer", exclusive=True) if billable and data.get("bill_rate") else usual
        if billable and rate <= 0:
            raise ValueError("Enter what the customer is charged for this")
        return {"is_billable": billable, "bill_rate": rate if billable else ZERO}

    def _cost_task(self, tid: str, project: Dict[str, Any], data: Dict[str, Any]) -> Any:
        return self._task(tid, project["id"], data["task_id"])["id"] if data.get("task_id") else None

    def issue_material(self, tid: str, cid: str, project_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Take material out of stock for a project, at its stock cost."""
        required(data, item_id="Item", warehouse_id="Store", qty="Quantity")
        with self.db.transaction(tid):
            project = self._open_project(tid, cid, project_id)
            item = self.inventory.get_item(tid, str(data["item_id"]))
            if not item or item["company_id"] != cid:
                raise KeyError("Item not found")
            if not any(w["id"] == data["warehouse_id"] and w["warehouse_type"] == "standard" for w in self.inventory.list_warehouses(tid, cid)):
                raise ValueError("Choose one of your stores")
            qty = round_qty(number(data["qty"], "Quantity", ZERO, exclusive=True))
            if qty <= 0:
                raise ValueError("The quantity is too small")
            batch = text(data.get("batch_no")) or None
            row = self._stamp(tid, cid, "pcst", actor)
            entry = self.inventory.record_stock_movement(
                tid, cid, item["id"], data["warehouse_id"], -float(qty), movement_type="issue", batch_no=batch, serial_no=text(data.get("serial_no")) or None,
                ref_type="proj_project", ref_id=project_id, actor_id=actor)
            value = abs(to_decimal(entry["total_value"]))
            unit_cost = to_decimal(entry["unit_cost"])
            usual = self._with_markup(project, unit_cost) if to_decimal(project["markup_pct"]) > 0 else to_decimal(item["selling_price"]) or round_money(unit_cost)
            row.update(
                project_id=project_id, task_id=self._cost_task(tid, project, data), category="material", cost_date=today_iso(), description=item["name"], item_id=item["id"],
                warehouse_id=data["warehouse_id"], batch_no=batch, qty=qty, unit_cost=unit_cost, amount=value, source_type="stock", source_id=entry["id"],
                **self._charge(project, data, usual))
            self._insert("proj_costs", row)
            self._journal(tid, cid, [(ACC_PROJECT_COST, value), (ACC_INVENTORY, -value)], f"{item['name']} used on {project['project_no']}", ("proj_cost", row["id"]), actor,
                          cost_center=project["cost_center_id"])
            self._log(tid, actor, "material_issued", "proj_cost", row["id"], {"project_no": project["project_no"], "item": item["sku"], "qty": str(qty)})
            return present(self._get("proj_costs", tid, row["id"], "Cost"))

    def return_material(self, tid: str, cid: str, cost_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Put unused material back into the store it came from, at the cost it left with."""
        with self.db.transaction(tid):
            cost = self._changeable_cost(tid, cid, cost_id)
            if cost["source_type"] != "stock":
                raise ValueError("Only material taken from stock can be returned")
            project = self._project(tid, cid, cost["project_id"])
            left = to_decimal(cost["qty"]) - to_decimal(cost["returned_qty"])
            qty = round_qty(number(data.get("qty"), "Quantity", ZERO, exclusive=True))
            if qty <= 0 or qty > left:
                raise ValueError(f"Only {left.normalize():f} can be returned")
            # The last return takes what is left of the value.
            value = to_decimal(cost["amount"]) if qty == left else round_money(to_decimal(cost["amount"]) * qty / left)
            back = self.inventory.record_stock_movement(
                tid, cid, cost["item_id"], cost["warehouse_id"], float(qty), unit_cost=float(value / qty), movement_type="return", batch_no=cost["batch_no"],
                ref_type="proj_project", ref_id=cost["project_id"], actor_id=actor)
            value = to_decimal(back["total_value"])
            self._update("proj_costs", tid, cost_id, {
                "returned_qty": to_decimal(cost["returned_qty"]) + qty, "amount": to_decimal(cost["amount"]) - value, "status": "reversed" if qty == left else "posted"})
            self._journal(tid, cid, [(ACC_INVENTORY, value), (ACC_PROJECT_COST, -value)], f"{cost['description']} returned from {project['project_no']}",
                          ("proj_cost", cost_id), actor, cost_center=project["cost_center_id"])
            self._log(tid, actor, "material_returned", "proj_cost", cost_id, {"qty": str(qty)})
            return present(self._get("proj_costs", tid, cost_id, "Cost"))

    def add_expense(self, tid: str, cid: str, project_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Money spent: paid now from bank or cash, or a supplier's bill to pay later."""
        required(data, description="What it was for", amount="Amount", paid_by="How it was paid")
        paid_by = choice(data["paid_by"], "How it was paid", ("bank", "cash", "bill"))
        category = choice(data.get("category") or "expense", "Type", ("expense", "subcontract", "material"))
        with self.db.transaction(tid):
            project = self._open_project(tid, cid, project_id)
            amount = money(data["amount"], "Amount", exclusive=True)
            tax_rate = percent(data.get("tax_rate"), "GST rate")
            tax = round_money(amount * tax_rate / HUNDRED)
            date = iso_date(data.get("cost_date") or today_iso(), "Date")
            if date > today_iso():
                raise ValueError("The date is in the future")
            row = {
                **self._stamp(tid, cid, "pcst", actor), "project_id": project_id, "task_id": self._cost_task(tid, project, data), "category": category,
                "cost_date": date, "description": text(data["description"]), "unit_cost": amount, "amount": amount, "tax_amount": tax,
                "paid_from": PAID_FROM.get(paid_by, ""), "source_type": "paid", **self._charge(project, data, self._with_markup(project, amount))}
            label = f"{row['description']} for {project['project_no']}"
            if paid_by == "bill":
                vendor = next((v for v in self._vendors(tid, cid) if v["id"] == data.get("vendor_id")), None)
                if not vendor:
                    raise ValueError("Choose the supplier who sent the bill")
                bill = self.finance.create_ap_bill(
                    tid, cid, vendor["id"], vendor["name"], [{"description": label, "qty": 1, "unit_cost": float(amount), "tax_rate": float(tax_rate), "account_code": ACC_PROJECT_COST}],
                    bill_date=date, vendor_invoice_no=text(data.get("bill_no")) or None, ref_type="proj_cost", ref_id=row["id"], actor_id=actor,
                    tds_rate=float(percent(data.get("tds_rate"), "TDS rate")))
                row.update(source_type="ap_bill", source_id=bill["id"], vendor_name=vendor["name"])
            else:
                self._journal(tid, cid, [(ACC_PROJECT_COST, amount), (ACC_INPUT_GST, tax), (PAID_FROM[paid_by], -(amount + tax))], label, ("proj_cost", row["id"]), actor,
                              date=date, cost_center=project["cost_center_id"])
            self._insert("proj_costs", row)
            self._log(tid, actor, "expense_added", "proj_cost", row["id"], {"project_no": project["project_no"], "description": row["description"], "amount": str(amount)})
            return present(self._get("proj_costs", tid, row["id"], "Cost"))

    def reverse_expense(self, tid: str, cid: str, cost_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            cost = self._changeable_cost(tid, cid, cost_id)
            if cost["source_type"] != "paid":
                raise ValueError("This came from a supplier's bill, so correct it in Accounts" if cost["source_type"] == "ap_bill" else "This can't be removed here")
            project = self._project(tid, cid, cost["project_id"])
            amount, tax = to_decimal(cost["amount"]), to_decimal(cost["tax_amount"])
            self._journal(tid, cid, [(cost["paid_from"], amount + tax), (ACC_PROJECT_COST, -amount), (ACC_INPUT_GST, -tax)],
                          f"Removed: {cost['description']} for {project['project_no']}", ("proj_cost", cost_id), actor, cost_center=project["cost_center_id"])
            self._update("proj_costs", tid, cost_id, {"status": "reversed", "amount": ZERO, "tax_amount": ZERO})
            self._log(tid, actor, "expense_removed", "proj_cost", cost_id, {"amount": str(amount)})
            return {"status": "reversed"}

    def _changeable_cost(self, tid: str, cid: str, cost_id: str) -> Dict[str, Any]:
        cost = self._get("proj_costs", tid, cost_id, "Cost", cid)
        self._open_project(tid, cid, cost["project_id"])
        cost = self._get("proj_costs", tid, cost_id, "Cost", cid)
        if cost["billing_id"]:
            raise ValueError("This is already invoiced to the customer")
        if cost["status"] == "reversed":
            raise ValueError("This was already taken back")
        return cost

    def list_costs(self, tid: str, cid: str, project_id: str) -> List[Dict[str, Any]]:
        self._project(tid, cid, project_id)
        rows = [present(c) for c in self._rows("proj_costs", tid, "cost_date DESC, created_at DESC", project_id=project_id)]
        tasks = {t["id"]: t["name"] for t in self._rows("proj_tasks", tid, project_id=project_id)}
        for r in rows:
            item = (self.inventory.get_item(tid, r["item_id"]) if r["item_id"] else None) or {}
            r.update(task_name=tasks.get(r["task_id"], ""), uom=item.get("uom", ""), net_qty=r["qty"] - r["returned_qty"])
        rows += [{
            "id": c["id"], "category": "expense", "cost_date": c["spent_on"], "description": f"{c['category']}: {c['description']}", "vendor_name": c["employee_name"],
            "amount": float(c["amount"]), "tax_amount": 0, "is_billable": 0, "source_type": "claim", "status": "posted", "task_name": "", "claim_no": c["claim_no"],
        } for c in self._claims(tid, cid, project_id)]
        return sorted(rows, key=lambda r: r["cost_date"], reverse=True)

    def _claims(self, tid: str, cid: str, project_id: str) -> List[Dict[str, Any]]:
        """Employees' expense claims for this project. HR posts them to the ledger, so here they only count as cost."""
        hr = self.services.get("hrms")
        return hr.project_claims(tid, cid, project_id) if hasattr(hr, "project_claims") else []

    def stock_choices(self, tid: str, cid: str) -> Dict[str, Any]:
        """Items and stores for the material form, without costs, so project staff need no stock rights."""
        return {
            "items": [{k: i[k] for k in ("id", "sku", "name", "uom", "available", "track_batch", "track_serial")} for i in self.inventory.list_items(tid, cid)],
            "warehouses": [{"id": w["id"], "name": w["name"]} for w in self.inventory.list_warehouses(tid, cid) if w["warehouse_type"] == "standard"],
        }
