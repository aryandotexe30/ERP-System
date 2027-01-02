from __future__ import annotations

import base64
import json
import random
from typing import Any, Dict, List

from packages.core.utils import to_decimal, today_iso
from packages.modules.po_automation.common import ROBOT, SEND
from packages.modules.po_automation.looked import STAGES
from packages.modules.po_automation.mailbox import MailboxMixin


class PoAutomationService(MailboxMixin):
    """Customer purchase orders, from the document to the shop floor."""

    def list_orders(self, tid: str, cid: str) -> Dict[str, Any]:
        self.free_stuck(tid, cid)
        customers = {c["id"]: c["name"] for c in self._rows("sales_customers", tid, company_id=cid)}
        out = []
        for order in self._rows("poa_orders", tid, "created_at DESC, ref_no DESC", company_id=cid):
            checks = json.loads(order["checks_json"])
            row = {**{k: order[k] for k in ("id", "ref_no", "status", "po_number", "po_date", "needed_by", "source", "filename", "problem", "created_at")}, "customer": customers.get(order["customer_id"], order["customer_name"]),
                   "value": float(order["order_value"]), "automatic": bool(order["automatic"]), "possible": bool(json.loads(order["plan_json"]).get("possible")), "waits_for": [c["text"] for level in ("stop", "ask") for c in checks if c["level"] == level]}
            if order["status"] == "done":
                track = self.track(tid, cid, order)
                row.update(stage=track["stage"], due=track["due"], last=track["last"], late=track["late"])
            out.append(row)
        return {"orders": out, "settings": self.settings(tid, cid), "mail": self._mail_state(self._mail(tid, cid))}

    def get_order(self, tid: str, cid: str, order_id: str) -> Dict[str, Any]:
        order = self._order(tid, cid, order_id)
        items = {i["id"]: i for i in self.db.fetchall("SELECT id, sku, name, uom, selling_price FROM inv_items WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        customer = self._customer(tid, cid, order["customer_id"]) if order["customer_id"] else None
        names = {u["id"]: u["full_name"] for u in self._rows("core_users", tid)}
        names[ROBOT] = "TarasAI"

        def label(item_id: str) -> Dict[str, Any]:
            item = items.get(item_id, {})
            return {"item_id": item_id, "sku": item.get("sku", ""), "name": item.get("name", ""), "uom": item.get("uom", "")}

        lines: List[Dict[str, Any]] = []
        for ln in self._lines(tid, order_id):
            ours = None
            if ln["item_id"] in items:
                ours = self.sales.resolve_unit_price(tid, cid, ln["item_id"], float(ln["qty"] or 1), customer["price_tier"] if customer else "standard")
            lines.append({**{k: ln[k] for k in ("id", "line_no", "raw", "code", "description", "unit", "needed_by", "score", "how", "price_use")}, **label(ln["item_id"]), "confirmed": bool(ln["confirmed"]), "our_price": ours,
                          **{k: float(ln[k]) if ln[k] else None for k in ("qty", "price", "tax_rate", "amount")}, "others": [{**label(o["item_id"]), "score": o["score"]} for o in json.loads(ln["others_json"])]})
        if order["status"] == "planning":
            self.free_stuck(tid, cid)
        found = json.loads(order["work_json"])
        advice = json.loads(order["advice_json"])
        plan = json.loads(order["plan_json"])
        return {
            **{k: order[k] for k in ("id", "ref_no", "status", "source", "sender", "filename", "content_type", "original_text", "read_by", "problem", "customer_id", "customer_name", "customer_how", "customer_score", "po_number", "po_date", "needed_by", "sales_order_id", "created_at", "decided_at")},
            "customer": customer["name"] if customer else "", "customer_known": bool(customer), "said": json.loads(order["read_json"]), "value": float(order["order_value"]), "automatic": bool(order["automatic"]), "has_file": bool(order["file_key"]),
            "work": [{"stage": k, "title": t, "found": found.get(k, "")} for k, t in STAGES] if order["status"] in ("reading", "planning") else [], "lines": lines, "checks": json.loads(order["checks_json"]), "plan": plan, "advice": advice if advice.get("key") == plan.get("key") else {},
            "track": self.track(tid, cid, order) if order["status"] == "done" else None,
            # Before the approval these are drafts of what would go out. After it, they are what did.
            "messages": [{**d, "state": "draft"} for d in self._drafts(tid, cid, order, plan, float(order["order_value"]))] if order["status"] == "review" and plan.get("possible") and customer else self.messages(tid, cid, order_id), "mail": self._mail_state(self._mail(tid, cid)),
            "events": [{"who": names.get(e["actor"], "Someone who left"), "what": e["what"], "at": e["created_at"]} for e in self._rows("poa_events", tid, "seq", order_id=order_id)],
        }

    def original(self, tid: str, cid: str, order_id: str) -> Dict[str, str]:
        order = self._order(tid, cid, order_id)
        if not order["file_key"]:
            raise KeyError("This order came as text")
        try:
            data = self.storage.get(tid, order["file_key"])
        except OSError:
            raise KeyError("The original file is no longer in storage") from None
        return {"filename": order["filename"] or order["ref_no"], "content_type": order["content_type"], "content_base64": base64.b64encode(data).decode()}

    # ── Keys for other programs ───────────────────────────────────────────
    def keys(self, tid: str) -> List[Dict[str, Any]]:
        rows = self._rows("core_api_keys", tid, "created_at", scopes_json=json.dumps([SEND]), is_active=1)
        return [{"id": r["id"], "name": r["name"], "starts": r["key_prefix"], "created_at": r["created_at"]} for r in rows]

    def add_key(self, tid: str, data: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
        """A key that can hand in orders and nothing else. It is shown once."""
        name = str(data.get("name") or "").strip()[:80]
        if not name:
            raise ValueError("Say what will use the key")
        with self.db.transaction(tid):
            made = self.auth.create_api_key(tid, user["id"], name, [SEND])
            self._log(tid, user["id"], "key_added", "core_api_key", made["id"], {"name": name})
        return {"key": made["api_key"]}

    def remove_key(self, tid: str, key_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            if not any(k["id"] == key_id for k in self.keys(tid)):
                raise KeyError("Key not found")
            self.db.execute("UPDATE core_api_keys SET is_active = 0 WHERE tenant_id = ? AND id = ?", (tid, key_id))
            self._log(tid, actor, "key_removed", "core_api_key", key_id)
        return {"keys": self.keys(tid)}

    def sample(self, tid: str, cid: str) -> Dict[str, str]:
        """A practice order in a customer's words, made from this company's own customers and items."""
        customers = [c for c in self._rows("sales_customers", tid, "name", company_id=cid) if int(c["is_active"])]
        sold = self.db.fetchall("SELECT * FROM inv_items WHERE tenant_id = ? AND company_id = ? AND is_active = 1 AND can_be_sold = 1 ORDER BY sku", (tid, cid))
        sold = [i for i in sold if to_decimal(i["selling_price"]) > 0 and i["category"] != "Scrap"]
        if not customers or not sold:
            raise ValueError("Add a customer and an item with a price first. The sample is made from your own list")
        made = {b["item_id"] for b in self._rows("mfg_boms", tid, company_id=cid, status="active")}
        dice = random.Random()
        customer = dice.choice(customers)
        first = dice.choice([i for i in sold if i["id"] in made] or sold)
        rest = [i for i in sold if i["id"] != first["id"]]
        chosen = [first, *dice.sample(rest, min(1, len(rest)))]
        lines = [f"{n}\t{i['sku']}\t{i['name']}\t{dice.choice((5, 10, 20))}\t{i['uom']}\t{self.sales.resolve_unit_price(tid, cid, i['id'], 5, customer['price_tier'])}" for n, i in enumerate(chosen, 1)]
        return {"text": "\n".join([customer["name"], *([f"GSTIN: {customer['gstin']}"] if customer["gstin"] else []), "PURCHASE ORDER", f"PO No: SAMPLE-{dice.randint(1000, 9999)}", f"PO Date: {today_iso()}", "", "Sl\tItem code\tDescription\tQty\tUnit\tRate", *lines])}
