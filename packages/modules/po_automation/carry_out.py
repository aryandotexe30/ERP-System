from __future__ import annotations

import datetime as dt
import json
import logging
from decimal import Decimal
from typing import Any, Callable, Dict, List

from packages.core.utils import new_id, qty_float, to_decimal, today_iso, utc_now_iso
from packages.modules.po_automation.common import ROBOT, decimal
from packages.modules.po_automation.matching import plain
from packages.modules.po_automation.teams import TeamsMixin
from packages.modules.po_automation.planner import buy_groups, long_date

logger = logging.getLogger(__name__)


class PlanChanged(ValueError):
    pass


class CarryOutMixin(TeamsMixin):
    """Turns a checked order into a sales order, reserved stock, work orders and purchases, or into nothing at all."""

    def settle(self, tid: str, cid: str, order_id: str) -> None:
        """Check and plan a new order, then ask a person for the go-ahead or, when the limits allow it, carry it out without one.

        Runs in the background. Each finding is saved as it is made, so the screen can show how far it is.
        """
        order, done = self._order(tid, cid, order_id), {}
        if order["status"] != "planning":
            return

        def tell(stage: str, found: str) -> None:
            done[stage] = found
            self._update("poa_orders", tid, order_id, {"work_json": done})
        seen, problem = None, ""
        try:
            seen = self.look(tid, cid, order, tell)
        except Exception as exc:  # the order stays, and opening it plans it again
            known = isinstance(exc, (ValueError, KeyError))
            if not known:
                logger.exception("Customer order %s could not be planned", order_id)
            problem = f"The plan could not be made. {exc.args[0]}" if known and exc.args else "The plan could not be made. Open the order to try again"
        with self.db.transaction(tid):
            self.db.lock_row("poa_orders", tid, order_id)
            if self._order(tid, cid, order_id)["status"] != "planning":
                return
            self._update("poa_orders", tid, order_id, {"status": "review", "problem": problem})
            if seen:
                self._save_look(tid, order_id, seen)
                self._event(tid, order_id, ROBOT, "Worked out the plan" if seen["plan"]["possible"] else "Looked at it. The plan needs a few answers first")
        if self.settings(tid, cid)["automatic"] and order["source"] != "email":  # an email can be forged, so a person approves it
            self._try_alone(tid, cid, order_id)
        self._tell(tid, cid, self._order(tid, cid, order_id))

    def _tell(self, tid: str, cid: str, order: Dict[str, Any]) -> None:
        """A notice in the Inbox once the background work on an order is over."""
        dms = self.services.get("dms")
        if not dms:
            return
        done = order["status"] == "done"
        asks = [c["text"] for c in json.loads(order["checks_json"]) if c["level"] in ("stop", "ask")]
        plan = json.loads(order["plan_json"])
        ready = order["status"] == "review" and plan.get("possible") and not any(c["level"] == "stop" for c in json.loads(order["checks_json"]))
        customer = self._customer(tid, cid, order["customer_id"])["name"] if order["customer_id"] else order["customer_name"]
        name = f"PO {order['po_number']} from {customer}" if order["po_number"] and customer else f"Customer order {order['ref_no']}"
        subject = f"{name} was set up by itself" if done else f"{name} is planned and waits for your approval" if ready else f"{name} needs you"
        body = " ".join(plan["words"]) if ready or done else order["problem"] or next(iter(asks), "")
        who = [u["id"] for u in self.auth.list_users(tid) if u["is_active"] and self.auth.scopes_allow(u["permissions"], "sales.write") and (not ready or not self._cannot(plan, lambda p, u=u: self.auth.scopes_allow(u["permissions"], p)))]
        dms.notify(tid, cid, "customer_po", subject, body, f"#/module/po_automation/incoming?id={order['id']}", user_ids=who or None, permission="sales.write", ref_id=order["id"])

    def _try_alone(self, tid: str, cid: str, order_id: str) -> None:
        try:
            with self.db.transaction(tid):
                order = self._waiting(tid, cid, order_id)
                seen = self.look(tid, cid, order)
                if seen["waits"] or not self.settings(tid, cid)["automatic"]:
                    return
                self._set_up(tid, cid, order, seen, ROBOT, automatic=True)
        except Exception as exc:  # everything was rolled back; a person takes over and sees why
            expected = isinstance(exc, (ValueError, KeyError, PermissionError))
            if not expected:
                logger.exception("Customer order %s was not carried out", order_id)
            why = str(exc.args[0]) if expected and exc.args else "Something went wrong in the program"
            with self.db.transaction(tid):
                self._event(tid, order_id, ROBOT, f"Could not be set up by itself, and nothing was changed. {why}")

    def go_ahead(self, tid: str, cid: str, order_id: str, plan_key: str, user: Dict[str, Any]) -> Dict[str, Any]:
        """A person accepts the plan they saw. If the facts have moved since, nothing happens and the new plan is shown."""
        try:
            with self.db.transaction(tid):
                order = self._waiting(tid, cid, order_id)
                seen = self.look(tid, cid, order)
                stops = [c["text"] for c in seen["checks"] if c["level"] == "stop"]
                if stops:
                    raise PlanChanged(stops[0])
                if seen["plan"]["key"] != plan_key:
                    raise PlanChanged("Stock or work has changed since this plan was made. Close this, look at the new plan, then go ahead")
                self._may(tid, user["id"], seen["plan"])
                self._set_up(tid, cid, order, seen, user["id"], automatic=False)
        except PlanChanged:
            self.refresh(tid, cid, order_id)
            raise
        return self.get_order(tid, cid, order_id)

    def _may(self, tid: str, user_id: str, plan: Dict[str, Any]) -> None:
        what = self._cannot(plan, lambda p: self.auth.has_permission(tid, user_id, p))
        if what:
            raise PermissionError(f"This plan would {what}, which your role can't do. Ask someone who can to approve it")

    @staticmethod
    def _cannot(plan: Dict[str, Any], can: Callable[[str], bool]) -> str:
        """What a plan does that this person may not do, or nothing."""
        for wanted, permission, what in ((plan["make"] or plan["outside"], "manufacturing.write", "start production"), (plan["buy"], "procurement.write", "buy from suppliers")):
            if wanted and not can(permission):
                return what
        return ""

    def _set_up(self, tid: str, cid: str, order: Dict[str, Any], seen: Dict[str, Any], actor: str, automatic: bool) -> None:
        """Runs inside the caller's transaction, so any failure takes everything back."""
        plan, limits = seen["plan"], self.settings(tid, cid)
        oid, note = order["id"], f"For customer PO {order['po_number']} ({order['ref_no']})"
        # The database allows one claim per customer and PO number, even if two servers try at once.
        self._insert("poa_claims", {"id": new_id("pak"), "tenant_id": tid, "company_id": cid, "customer_id": order["customer_id"], "po_plain": plain(order["po_number"]), "order_id": oid})
        main = self.mfg._warehouse(tid, cid, None)

        lines, held = [], []
        split = plan["choice"] == "split"
        by_line = {ln["line_id"]: ln for ln in plan["lines"]}
        option = next(o for o in plan["options"] if o["id"] == plan["choice"])
        for p in seen["priced"]:
            planned = by_line[p["line"]["id"]]
            parts = [(planned["now"], option["parts"][0]["day"], planned["now"]), (planned["later"], planned["ready"], 0)] if split else [(planned["qty"], option["last"], planned["now"])]
            for qty, day, now in parts:
                if qty > 0:
                    lines.append({"item_id": p["item"]["id"], "description": p["item"]["name"], "qty": qty, "unit_price": p["rate"], "promised_date": day})
                    held.append(now)
        sale = self.sales.create_sales_order(tid, cid, order["customer_id"], lines, warehouse_id=main, reserve_stock=False, actor_id=order["created_by"] if automatic else actor,
                                             customer_po_no=order["po_number"], customer_po_date=order["po_date"])
        self._link(tid, oid, "sales_order", sale["id"], sale["order_no"], f"Sales order for {sale['customer_name']}")
        # Each saved line takes its share of the stock the plan set aside for its item and date.
        share: Dict[Any, float] = {}
        for line, now in zip(lines, held):
            key = (line["item_id"], line["promised_date"])
            share[key] = share.get(key, 0) + now
        holds = {}
        for saved in sale["lines"]:
            key = (saved["item_id"], saved["promised_date"])
            take = min(share.get(key, 0), float(saved["qty"]))
            share[key] = share.get(key, 0) - take
            if take > 0:
                holds[saved["id"]] = take
        got = self.sales.reserve_order_stock(tid, cid, sale["id"], main, holds, actor) if holds else {}
        if any(got.get(k, 0) + 0.00005 < v for k, v in holds.items()):
            raise ValueError("Some of the stock was taken while this was being set up. Try again")

        for job in plan["make"]:
            made = self.mfg.create_work_order(tid, cid, {"item_id": job["item_id"], "qty": job["qty"], "planned_start": job["start"], "due_date": job["finish"], "sales_order_id": sale["id"], "notes": note}, actor)
            self._link(tid, oid, "work_order", made["id"], made["wo_no"], f"Make {qty_float(job['qty']):g} {job['uom']} of {job['name']}")
            self.put_names(tid, cid, oid, job, self.mfg.release_work_order(tid, cid, made["id"], {"allow_shortage": True}, actor), plan)
        for job in plan["outside"]:
            sent = self.mfg.create_subcontract_order(tid, cid, {"item_id": job["item_id"], "qty": job["qty"], "vendor_id": job["vendor_id"], "rate": job["unit_cost"], "due_date": job["finish"]}, actor)
            self._link(tid, oid, "subcontract_order", sent["id"], sent["sc_no"], f"Job work: {qty_float(job['qty']):g} {job['uom']} of {job['name']}")
        self._buy(tid, cid, oid, plan["buy"], automatic and limits["purchases_wait"], actor)

        self._update("poa_orders", tid, oid, {
            "status": "done", "sales_order_id": sale["id"], "automatic": automatic, "decided_by": actor, "decided_at": utc_now_iso(), "checks_json": seen["checks"], "plan_json": plan, "order_value": to_decimal(sale["grand_total"])})
        numbers: Dict[str, List[str]] = {}
        for link in self._rows("poa_links", tid, "seq", order_id=oid):
            numbers.setdefault(link["kind"], []).append(link["ref_no"])
        waiting = [r["po_no"] for r in self.db.fetchall("SELECT p.po_no FROM proc_purchase_orders p JOIN poa_links l ON l.ref_id = p.id WHERE l.tenant_id = ? AND l.order_id = ? AND p.status = 'pending_approval'", (tid, oid))]
        self._send_out(tid, cid, oid, self._drafts(tid, cid, order, plan, to_decimal(sale["grand_total"]), numbers, waiting), actor)
        self._event(tid, oid, actor, "Set everything up by itself, within your limits" if automatic else "Accepted the plan, and everything was set up")
        self._log(tid, actor, "order_carried_out", "poa_order", oid, {"po_number": order["po_number"], "sales_order": sale["order_no"], "automatic": automatic})

    def _buy(self, tid: str, cid: str, oid: str, wanted: List[Dict[str, Any]], always_wait: bool, actor: str) -> None:
        """One purchase order per supplier and arrival day. Items nobody has supplied yet go to Purchases as a request."""
        for group in buy_groups(wanted):
            vendor_id, arrives, needs = group["vendor_id"], group["arrives"], group["needs"]
            names = ", ".join(f"{qty_float(n['qty']):g} {n['uom']} of {n['name']}" for n in needs)
            lines = [{"item_id": n["item_id"], "sku": n["sku"], "description": n["name"], "qty": n["qty"], "unit_cost": n.get("unit_cost") or 0, "estimated_cost": n.get("unit_cost") or 0,
                      "tax_rate": float(self._item(tid, cid, n["item_id"])["tax_rate"])} for n in needs]
            if vendor_id:
                made = self.procurement.create_po(tid, cid, vendor_id, lines, expected_date=arrives, approval_threshold=0 if always_wait else None, actor_id=actor)
                self._link(tid, oid, "purchase_order", made["id"], made["po_no"], f"Buy {names} from {made['vendor_name']}")
            else:
                made = self.procurement.create_requisition(tid, cid, lines, actor, "Production", "mrp")
                self._link(tid, oid, "requisition", made["id"], made["req_no"], f"Find a supplier for {names}")

    def order_requested(self, tid: str, cid: str, order_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Turn what was only asked for, because nobody had supplied it before, into a purchase order."""
        costs = data.get("costs")
        if not isinstance(costs, dict):
            raise ValueError("Enter what each item costs")
        with self.db.transaction(tid):
            self.db.lock_row("poa_orders", tid, order_id)
            self._order(tid, cid, order_id)
            link = next((x for x in self._rows("poa_links", tid, order_id=order_id, kind="requisition") if x["ref_id"] == data.get("requisition_id")), None)
            if not link:
                raise KeyError("Purchase request not found")
            req = self.procurement.get_requisition(tid, link["ref_id"])
            if req["status"] not in ("open", "approved"):
                raise ValueError(f"{req['req_no']} has already been dealt with")
            vendor = next(iter(self._rows("proc_vendors", tid, id=str(data.get("vendor_id") or ""), company_id=cid)), None)
            if not vendor:
                raise ValueError("Choose the supplier")
            lines, days = [], 0
            for need in req["items"]:
                item = self._item(tid, cid, need["item_id"])
                cost = decimal(costs.get(item["id"]), f"The price of {item['name']}")
                if cost <= 0:
                    raise ValueError(f"Enter the price of {item['name']}")
                lines.append({"item_id": item["id"], "description": item["name"], "qty": need["qty"], "unit_cost": cost, "tax_rate": item["tax_rate"]})
                days = max(days, int(item["lead_time_days"]))
            arrives = (dt.date.today() + dt.timedelta(days=days)).isoformat()
            made = self.procurement.create_po(tid, cid, vendor["id"], lines, expected_date=arrives, actor_id=actor, requisition_id=req["id"])
            names = ", ".join(f"{qty_float(ln['qty']):g} of {ln['description']}" for ln in lines)
            self._link(tid, order_id, "purchase_order", made["id"], made["po_no"], f"Buy {names} from {made['vendor_name']}")
            self._tell_supplier(tid, cid, order_id, made, [{**ln, "name": ln["description"], "uom": self._item(tid, cid, ln["item_id"])["uom"]} for ln in lines], actor)
            self._event(tid, order_id, actor, f"Ordered {names} from {made['vendor_name']}")
        return self.get_order(tid, cid, order_id)

    def _link(self, tid: str, order_id: str, kind: str, ref_id: str, ref_no: str, label: str) -> None:
        seq = len(self._rows("poa_links", tid, order_id=order_id)) + 1
        self._insert("poa_links", {"id": new_id("pax"), "tenant_id": tid, "order_id": order_id, "seq": seq, "kind": kind, "ref_id": ref_id, "ref_no": ref_no, "label": label[:400]})

    # ── Taking it back ────────────────────────────────────────────────────
    def undo(self, tid: str, cid: str, order_id: str, reason: str, user: Dict[str, Any]) -> Dict[str, Any]:
        """Cancel everything the order set up. Refused as a whole once any part of it has started."""
        actor = user["id"]
        with self.db.transaction(tid):
            self.db.lock_row("poa_orders", tid, order_id)
            order = self._order(tid, cid, order_id)
            if order["status"] != "done":
                raise ValueError("Only an order that was set up can be undone")
            self._may(tid, actor, json.loads(order["plan_json"]))
            why = f"Customer PO {order['po_number']} undone" + (f": {reason.strip()}" if reason.strip() else "")
            for link in self._rows("poa_links", tid, "seq DESC", order_id=order_id):
                self._cancel(tid, cid, link, why, actor)
            self._take_back(tid, cid, order, actor)
            self.db.execute("DELETE FROM poa_claims WHERE tenant_id = ? AND order_id = ?", (tid, order_id))
            self.db.execute("DELETE FROM poa_work WHERE tenant_id = ? AND order_id = ?", (tid, order_id))
            self.db.execute("DELETE FROM poa_links WHERE tenant_id = ? AND order_id = ?", (tid, order_id))
            self._update("poa_orders", tid, order_id, {"status": "undone", "decided_by": actor, "decided_at": utc_now_iso()})
            self._event(tid, order_id, actor, "Undone, and everything it had set up was cancelled" + (f": {reason.strip()}" if reason.strip() else ""))
            self._log(tid, actor, "order_undone", "poa_order", order_id, {"reason": reason[:300]})
        return self.get_order(tid, cid, order_id)

    def _cancel(self, tid: str, cid: str, link: Dict[str, Any], why: str, actor: str) -> None:
        kind, ref = link["kind"], link["ref_id"]
        if kind == "sales_order":
            if self.sales.get_sales_order(tid, ref)["status"] != "cancelled":
                self.sales.cancel_sales_order(tid, cid, ref, why, actor)
        elif kind == "work_order":
            if self.mfg.get_work_order(tid, cid, ref)["status"] != "cancelled":
                try:
                    self.mfg.cancel_work_order(tid, cid, ref, actor)
                except ValueError:
                    raise ValueError(f"Work has started on {link['ref_no']}, so this can't be undone as a whole. Cancel the parts you don't need one by one") from None
        elif kind == "purchase_order":
            po = self.procurement.get_po(tid, ref)
            if po["status"] not in ("cancelled", "rejected"):
                self.procurement.cancel_po(tid, cid, ref, why, actor)
                self.db.execute("UPDATE core_approval_requests SET status = 'rejected', updated_at = ? WHERE tenant_id = ? AND id = ? AND status = 'pending'", (utc_now_iso(), tid, po["approval_request_id"] or ""))
        elif kind == "requisition":
            req = self.procurement.get_requisition(tid, ref)
            if req["status"] != "rejected":  # refuses while a purchase order for it is still open
                self.procurement.cancel_requisition(tid, cid, ref, why, actor)
        else:
            job = self.db.fetchone("SELECT status FROM mfg_subcontract_orders WHERE tenant_id = ? AND id = ?", (tid, ref)) or {}
            if job.get("status") == "open" and self.mfg.close_subcontract(tid, cid, ref, actor)["status"] != "cancelled" or job.get("status") in ("received", "closed"):
                raise ValueError(f"Materials have already gone out on {link['ref_no']}, so this can't be undone as a whole")

    # ── Keeping up with it ────────────────────────────────────────────────
    def on_goods_in(self, envelope: Dict[str, Any]) -> None:
        """Made or bought goods for an order are set aside for it as they reach the store."""
        tid, got = envelope["tenant_id"], envelope["payload"]
        link = self.db.fetchone("SELECT order_id FROM poa_links WHERE tenant_id = ? AND ref_id = ?", (tid, got.get("po_id") or got.get("id") or ""))
        if not link:
            return
        order = self.db.fetchone("SELECT * FROM poa_orders WHERE tenant_id = ? AND id = ? AND status = 'done'", (tid, link["order_id"]))
        if not order:
            return
        arrived = {got["item_id"]} if got.get("item_id") else {ln["item_id"] for ln in self.db.fetchall("SELECT item_id FROM proc_grn_lines WHERE tenant_id = ? AND grn_id = ?", (tid, got["id"]))}
        sale = self.sales.get_sales_order(tid, order["sales_order_id"])
        want = {ln["id"]: float(to_decimal(ln["qty"]) - to_decimal(ln["delivered_qty"])) for ln in sale["lines"] if ln["item_id"] in arrived}
        if want:
            self.sales.reserve_order_stock(tid, order["company_id"], sale["id"], self.mfg._warehouse(tid, order["company_id"], None), want, ROBOT)

    def track(self, tid: str, cid: str, order: Dict[str, Any]) -> Dict[str, Any]:
        """Where a set-up order stands now, from the records themselves."""
        today, links = today_iso(), []
        late: List[str] = []
        to_order = 0
        done = {"work_order": [0, 0], "purchase_order": [0, 0]}
        for link in self._rows("poa_links", tid, "seq", order_id=order["id"]):
            kind, ref = link["kind"], link["ref_id"]
            row: Dict[str, Any] = {"kind": kind, "id": ref, "number": link["ref_no"], "label": link["label"], "due": "", "progress": None}
            if kind == "work_order":
                wo = self.db.fetchone("SELECT * FROM mfg_work_orders WHERE tenant_id = ? AND id = ?", (tid, ref)) or {}
                cards = self._rows("mfg_job_cards", tid, wo_id=ref)
                finished = wo.get("status") in ("completed", "closed")
                row.update(status=wo.get("status", ""), due=wo.get("due_date", ""), progress=f"{sum(c['status'] == 'completed' for c in cards)} of {len(cards)} steps" if cards else "")
                if any(c["qc_status"] == "pending" and to_decimal(c["qty_good"]) > 0 for c in cards):
                    row["progress"] += ", waiting for a quality check"
            elif kind == "purchase_order":
                po = self.db.fetchone("SELECT status, expected_date FROM proc_purchase_orders WHERE tenant_id = ? AND id = ?", (tid, ref)) or {}
                finished = po.get("status") in ("received", "billed")
                row.update(status=po.get("status", ""), due=po.get("expected_date", ""))
            elif kind == "requisition":
                req = self.procurement.get_requisition(tid, ref)
                finished = req["status"] == "converted"
                items = [self._item(tid, cid, n["item_id"]) for n in req["items"]] if req["status"] in ("open", "approved") else []
                row["items"] = [{"item_id": i["id"], "name": i["name"], "uom": i["uom"], "qty": n["qty"], "cost": float(i["standard_cost"])} for i, n in zip(items, req["items"])]
                to_order += bool(items)
                row.update(status={"converted": "ordered"}.get(req["status"], req["status"]))
            elif kind == "subcontract_order":
                sc = self.db.fetchone("SELECT status, due_date FROM mfg_subcontract_orders WHERE tenant_id = ? AND id = ?", (tid, ref)) or {}
                finished = sc.get("status") in ("received", "closed")
                row.update(status=sc.get("status", ""), due=sc.get("due_date", ""))
            else:
                sale = self.sales.get_sales_order(tid, ref)
                finished = sale["status"] in ("delivered", "invoiced")
                open_dates = [ln["promised_date"] for ln in sale["lines"] if ln["promised_date"] and to_decimal(ln["delivered_qty"]) < to_decimal(ln["qty"])]
                row.update(status=sale["status"], due=min(open_dates, default=""), last=max(open_dates, default=""))
            if kind in done and row["status"] not in ("cancelled", "rejected"):
                done[kind][0] += finished
                done[kind][1] += 1
            if row["due"] and row["due"] < today and not finished and row["status"] not in ("cancelled", "rejected"):
                late.append(f"{row['number']} was due on {long_date(row['due'])}")
            links.append(row)
        sale_row = next((r for r in links if r["kind"] == "sales_order"), {"status": "", "due": ""})
        waiting = [r["number"] for r in links if r["status"] == "pending_approval"]
        if sale_row["status"] == "cancelled":
            stage = "Cancelled"
        elif sale_row["status"] in ("delivered", "invoiced"):
            stage = "Sent"
        elif waiting:
            stage = "Waiting for approval to buy"
        elif to_order:
            stage = "Needs a supplier"
        elif done["purchase_order"][0] < done["purchase_order"][1]:
            stage = "Waiting for materials"
        elif done["work_order"][0] < done["work_order"][1]:
            stage = "Being made"
        else:
            stage = "Ready to send"
        return {"stage": stage, "links": links, "late": late, "due": sale_row["due"], "last": sale_row.get("last", ""), "approvals": waiting, "people": self.who_works(tid, cid, order["id"]), "made": done["work_order"], "bought": done["purchase_order"]}
