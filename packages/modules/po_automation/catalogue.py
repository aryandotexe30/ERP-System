from __future__ import annotations

import base64
from decimal import Decimal
from typing import Any, Dict, List

from packages.core.utils import new_id, qty_float, round_money, to_decimal, utc_now_iso
from packages.modules.po_automation.common import PoaBase, decimal
from packages.modules.po_automation.matching import plain
from packages.modules.po_automation.reading import unit

MAX_PICTURE = 2 * 1024 * 1024


def picture_type(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


class CatalogueMixin(PoaBase):
    """The company's own item list, with what a customer's order needs to be understood: other names, packs and prices."""

    def catalogue(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        names: Dict[str, int] = {}
        for row in self._rows("poa_item_names", tid, company_id=cid):
            names[row["item_id"]] = names.get(row["item_id"], 0) + 1
        packs: Dict[str, List[str]] = {}
        for row in self._rows("poa_item_packs", tid, "unit", company_id=cid):
            packs.setdefault(row["item_id"], []).append(f"{row['unit']} of {qty_float(row['holds']):g}")
        made = {b["item_id"] for b in self._rows("mfg_boms", tid, company_id=cid, status="active")}
        rules = {p["item_id"] for p in self._rows("sales_price_lists", tid, company_id=cid)}
        cards = {c["item_id"]: c for c in self._rows("poa_item_cards", tid, company_id=cid)}
        items = self.db.fetchall("SELECT * FROM inv_items WHERE tenant_id = ? AND company_id = ? AND can_be_sold = 1 AND is_active = 1 ORDER BY name, sku", (tid, cid))
        return [{
            **{k: i[k] for k in ("id", "sku", "name", "category", "uom", "hsn_sac")}, "price": float(i["selling_price"]), "tax_rate": float(i["tax_rate"]), "lead_time_days": int(i["lead_time_days"]),
            "made_here": i["id"] in made, "names": names.get(i["id"], 0), "packs": packs.get(i["id"], []), "special_prices": i["id"] in rules, "has_picture": bool(cards.get(i["id"], {}).get("picture_key")),
        } for i in items]

    def catalogue_item(self, tid: str, cid: str, item_id: str) -> Dict[str, Any]:
        item = self._item(tid, cid, item_id)
        cards = self._rows("poa_item_cards", tid, item_id=item_id)
        card = cards[0] if cards else {"details": "", "picture_key": "", "picture_type": ""}
        customers = {c["id"]: c["name"] for c in self._rows("sales_customers", tid, company_id=cid)}
        picture = ""
        if card["picture_key"]:
            try:
                picture = f"data:{card['picture_type']};base64,{base64.b64encode(self.storage.get(tid, card['picture_key'])).decode()}"
            except (OSError, KeyError):
                picture = ""  # the file is gone; the rest of the card is still useful
        return {
            **{k: item[k] for k in ("id", "sku", "name", "category", "uom", "hsn_sac", "barcode")}, "price": float(item["selling_price"]), "tax_rate": float(item["tax_rate"]), "lead_time_days": int(item["lead_time_days"]),
            "stock": self.inventory.get_stock_balance(tid, cid, item_id)["available"], "details": card["details"], "picture": picture,
            "names": [{"id": n["id"], "name": n["name"], "customer": customers.get(n["customer_id"], ""), "learned": n["source"] == "learned"} for n in self._rows("poa_item_names", tid, "customer_id, name", item_id=item_id)],
            "packs": [{"id": p["id"], "unit": p["unit"], "holds": float(p["holds"])} for p in self._rows("poa_item_packs", tid, "unit", item_id=item_id)],
            "prices": [{"tier": p["tier"], "min_qty": float(p["min_qty"]), "price": float(round_money(to_decimal(p["unit_price"]) * (1 - to_decimal(p["discount_pct"]) / 100)))} for p in self._rows("sales_price_lists", tid, "tier, min_qty", item_id=item_id)],
            "tiers": sorted({"standard", *(c["price_tier"] for c in self._rows("sales_customers", tid, company_id=cid))}),
            "customers": [{"id": k, "name": v} for k, v in sorted(customers.items(), key=lambda c: c[1])],
        }

    def add_name(self, tid: str, cid: str, item_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._item(tid, cid, item_id)
            customer_id = str(data.get("customer_id") or "")
            if customer_id:
                self._customer(tid, cid, customer_id)
            self._save_name(tid, cid, item_id, customer_id, str(data.get("name") or ""), "typed", actor)
        return self.catalogue_item(tid, cid, item_id)

    def _save_name(self, tid: str, cid: str, item_id: str, customer_id: str, name: str, source: str, actor: str) -> None:
        name = " ".join(name.split())[:200]
        key = plain(name)
        if len(key) < 2:
            raise ValueError("Enter a name or part number")
        taken = self._rows("poa_item_names", tid, company_id=cid, customer_id=customer_id, plain=key)
        if taken and taken[0]["item_id"] == item_id:
            return
        if taken and source == "typed":
            raise ValueError(f"{name} already stands for {self._item(tid, cid, taken[0]['item_id'])['name']}. Remove it there first")
        if taken:  # a person has just corrected what was learned before
            self.db.execute("DELETE FROM poa_item_names WHERE tenant_id = ? AND id = ?", (tid, taken[0]["id"]))
        self._insert("poa_item_names", {"id": new_id("pan"), "tenant_id": tid, "company_id": cid, "item_id": item_id, "customer_id": customer_id, "name": name, "plain": key, "source": source, "created_by": actor, "created_at": utc_now_iso()})
        self._log(tid, actor, "name_added", "inv_item", item_id, {"name": name, "customer_id": customer_id, "source": source})

    def remove_name(self, tid: str, cid: str, item_id: str, name_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM poa_item_names WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND id = ?", (tid, cid, item_id, name_id))
            self._log(tid, actor, "name_removed", "inv_item", item_id, {"name_id": name_id})
        return self.catalogue_item(tid, cid, item_id)

    def set_pack(self, tid: str, cid: str, item_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """How many stock units one box, set or other pack holds. Zero removes the pack."""
        code = unit(data.get("unit"))
        holds = decimal(data.get("holds"), "How many it holds")
        with self.db.transaction(tid):
            item = self._item(tid, cid, item_id)
            if not code or code == unit(item["uom"]):
                raise ValueError(f"Choose a unit other than {item['uom']}, which this item is counted in")
            if holds < 0 or holds > 10**6:
                raise ValueError("How many it holds should be more than zero")
            self.db.execute("DELETE FROM poa_item_packs WHERE tenant_id = ? AND item_id = ? AND unit = ?", (tid, item_id, code))
            if holds:
                self._insert("poa_item_packs", {"id": new_id("pap"), "tenant_id": tid, "company_id": cid, "item_id": item_id, "unit": code, "holds": holds})
            self._log(tid, actor, "pack_set", "inv_item", item_id, {"unit": code, "holds": str(holds)})
        return self.catalogue_item(tid, cid, item_id)

    def set_price(self, tid: str, cid: str, item_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        tier = str(data.get("tier") or "").strip().lower()[:40]
        price, least = decimal(data.get("price"), "The price"), decimal(data.get("min_qty") or 1, "The quantity")
        if not tier or price <= 0 or least <= 0:
            raise ValueError("Choose a price group and enter a price and quantity above zero")
        with self.db.transaction(tid):
            self._item(tid, cid, item_id)
            self.sales.set_price_rule(tid, cid, tier, item_id, float(price), float(least))
            self._log(tid, actor, "price_set", "inv_item", item_id, {"tier": tier, "price": str(price), "min_qty": str(least)})
        return self.catalogue_item(tid, cid, item_id)

    def set_card(self, tid: str, cid: str, item_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        item = self._item(tid, cid, item_id)
        changes: Dict[str, Any] = {}
        if "details" in data:
            changes["details"] = str(data["details"] or "").strip()[:2000]
        if data.get("picture_base64"):
            try:
                raw = base64.b64decode(data["picture_base64"], validate=True)
            except ValueError:
                raise ValueError("The picture did not arrive whole. Choose it again") from None
            kind = picture_type(raw)
            if not kind or len(raw) > MAX_PICTURE:
                raise ValueError("Choose a PNG, JPEG or WebP picture of up to 2 MB")
            key = f"catalogue/{item['id']}"
            self.storage.put(tid, key, raw, kind)
            changes.update(picture_key=key, picture_type=kind)
        with self.db.transaction(tid):
            rows = self._rows("poa_item_cards", tid, item_id=item_id)
            if rows and changes:
                self._update("poa_item_cards", tid, rows[0]["id"], changes)
            elif changes:
                self._insert("poa_item_cards", {"id": new_id("pac"), "tenant_id": tid, "company_id": cid, "item_id": item_id, **changes})
            if "lead_time_days" in data or "price" in data:
                wanted = {"lead_time_days": data.get("lead_time_days"), "selling_price": data.get("price")}
                self.inventory.update_item(tid, cid, item_id, {k: v for k, v in wanted.items() if v is not None}, actor)
            self._log(tid, actor, "card_changed", "inv_item", item_id, {"details": "details" in changes, "picture": "picture_key" in changes})
        return self.catalogue_item(tid, cid, item_id)

    def to_stock_units(self, tid: str, item: Dict[str, Any], wanted: str) -> Decimal:
        """How many stock units one of the customer's units is. Zero when that is not known."""
        own = unit(item["uom"])
        if not wanted or wanted == own:
            return Decimal(1)
        for pack in self._rows("poa_item_packs", tid, item_id=item["id"]):
            if pack["unit"] == wanted:
                return to_decimal(pack["holds"])
        try:
            return to_decimal(self.inventory.convert_uom(tid, 1, wanted, item["uom"]))
        except ValueError:
            known = {("DZ", "PCS"): 12, ("KG", "GM"): 1000, ("TON", "KG"): 1000}
            return Decimal(known.get((wanted, own), 0))
