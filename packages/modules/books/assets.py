"""Machines, vehicles, computers and other things kept for years: what they cost, how their value is charged to the years, and their sale.

Depreciation is always worked out in full from the day an asset came into use up to the chosen day. Only what is not in the books yet is posted. So a
period can't be charged twice, a missed month is caught up, and roundings never add up. The usual lives come from Schedule II of the Companies Act, 2013,
checked in December 2026. These are the figures of the books: income tax has its own rates, which work on groups of assets.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List

from packages.core.utils import money_float, new_id, round_money, to_decimal, today_iso, utc_now_iso
from packages.modules.books.ledger import day, year_start

ZERO = Decimal("0")
GROSS, CHARGED, COST, GAIN, LOSS, SALES = "1400", "1410", "6200", "4200", "6210", "4000"
KINDS = {  # usual life in years
    "Machinery": 15, "Electrical fittings": 10, "Furniture": 10, "Office equipment": 5, "Computers": 3, "Cars": 8, "Two-wheelers": 10, "Goods vehicles": 8, "Factory building": 30, "Other": 10,
}


def _date(iso: str) -> dt.date:
    return dt.date.fromisoformat(iso)


def _end_of_life(bought: str, years: int) -> dt.date:
    d = _date(bought)
    return dt.date(d.year + years, d.month, min(d.day, 28) if d.month == 2 else d.day)


def charged_by(asset: Dict[str, Any], on: str) -> Decimal:
    """All depreciation up to the end of a day. The first day of use counts.

    Straight line: the cost less the value at the end of life, spread evenly over the days.
    Reducing balance: a rate on the value at the start of each financial year, by days when only part of the year counts.
    """
    since, opening = asset["starts_on"], asset["opening"]
    limit = asset["cost"] - asset["salvage"]
    if on < since or opening >= limit:
        return opening
    if asset["method"] == "SLM":
        last = _end_of_life(asset["bought"], asset["life"])
        whole = max((last - _date(since)).days, 1)
        held = min((_date(on) - _date(since)).days + 1, whole)
        return opening + round_money((limit - opening) * held / whole)
    total, start = opening, since
    while start <= on:
        first = _date(year_start(start))
        following = dt.date(first.year + 1, 4, 1)
        end = min(_date(on) + dt.timedelta(days=1), following)
        total = min(total + round_money((asset["cost"] - total) * asset["rate"] / 100 * (end - _date(start)).days / (following - first).days), limit)
        start = end.isoformat()
    return total


class AssetService:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db, self.finance, self.books, self.audit = services["db"], services["finance"], services["books"], services["audit"]

    # ── The register ──────────────────────────────────────────────────────
    def _assets(self, tenant_id: str, company_id: str, only: str = "") -> List[Dict[str, Any]]:
        sql = "SELECT a.*, b.starts_on, b.opening, b.sold_on, b.sold_for FROM fin_fixed_assets a LEFT JOIN books_assets b ON b.tenant_id = a.tenant_id AND b.asset_id = a.id WHERE a.tenant_id = ? AND a.company_id = ?"
        rows = self.db.fetchall(sql + (" AND a.id = ?" if only else "") + " ORDER BY a.purchase_date, a.asset_code", (tenant_id, company_id) + ((only,) if only else ()))
        return [{
            "id": a["id"], "code": a["asset_code"], "name": a["name"], "kind": a["category"], "place": a["location"], "bought": a["purchase_date"], "cost": to_decimal(a["purchase_cost"]), "salvage": to_decimal(a["salvage_value"]),
            "life": int(a["useful_life_years"]), "method": "WDV" if a["depreciation_method"] == "WDV" else "SLM", "rate": to_decimal(a["wdv_rate_pct"]), "posted": to_decimal(a["accumulated_depreciation"]),
            "starts_on": a["starts_on"] or a["purchase_date"], "opening": to_decimal(a["opening"] or 0), "sold_on": a["sold_on"] or "", "sold_for": to_decimal(a["sold_for"] or 0), "active": a["status"] == "active",
        } for a in rows]

    def register(self, tenant_id: str, company_id: str, on: str) -> Dict[str, Any]:
        on = day(on or today_iso())
        rows = []
        gross = posted = to_post = ZERO
        for a in self._assets(tenant_id, company_id):
            left = max(charged_by(a, on) - a["posted"], ZERO) if a["active"] else ZERO
            if a["active"]:
                gross, posted, to_post = gross + a["cost"], posted + a["posted"], to_post + left
            rows.append({**{k: money_float(v) if isinstance(v, Decimal) and k != "rate" else v for k, v in a.items()}, "rate": float(a["rate"]), "value": money_float(a["cost"] - a["posted"]) if a["active"] else 0, "to_post": money_float(left)})
        ledger = {"gross": self.books.balance(tenant_id, company_id, GROSS), "charged": -self.books.balance(tenant_id, company_id, CHARGED)}
        return {
            "on": on, "assets": rows, "kinds": [{"name": k, "life": v} for k, v in KINDS.items()], "gross": money_float(gross), "charged": money_float(posted), "value": money_float(gross - posted), "to_post": money_float(to_post),
            "ledger_gross": money_float(ledger["gross"]), "ledger_charged": money_float(ledger["charged"]), "agrees": ledger["gross"] == gross and ledger["charged"] == posted, "schedule": self.schedule(tenant_id, company_id, on),
        }

    def schedule(self, tenant_id: str, company_id: str, on: str) -> Dict[str, Any]:
        """The fixed asset schedule from the start of the financial year up to a day, for each kind of asset."""
        first = year_start(on)
        kinds: Dict[str, Dict[str, Decimal]] = {}
        entries = self.db.fetchall("SELECT asset_id, period_date, amount FROM fin_depreciation_entries WHERE tenant_id = ? AND company_id = ? AND period_date <= ?", (tenant_id, company_id, on))
        for a in self._assets(tenant_id, company_id):
            brought_in = a["starts_on"] > a["bought"]
            came = (_date(a["starts_on"]) - dt.timedelta(days=1)).isoformat() if brought_in else a["bought"]
            if came > on or (a["sold_on"] and a["sold_on"] < first):
                continue
            row = kinds.setdefault(a["kind"] or "Other", {k: ZERO for k in ("cost_start", "added", "sold", "charged_start", "charge", "charged_sold")})
            row["cost_start" if came < first or brought_in else "added"] += a["cost"]
            before = a["opening"] + sum((to_decimal(e["amount"]) for e in entries if e["asset_id"] == a["id"] and e["period_date"] < first), ZERO)
            during = sum((to_decimal(e["amount"]) for e in entries if e["asset_id"] == a["id"] and e["period_date"] >= first), ZERO)
            row["charged_start"] += before
            row["charge"] += during
            if a["sold_on"] and a["sold_on"] <= on:
                row["sold"] += a["cost"]
                row["charged_sold"] += before + during
        total = {k: ZERO for k in ("cost_start", "added", "sold", "cost_end", "charged_start", "charge", "charged_sold", "charged_end", "value_end")}
        rows = []
        for kind, r in sorted(kinds.items()):
            r["cost_end"], r["charged_end"] = r["cost_start"] + r["added"] - r["sold"], r["charged_start"] + r["charge"] - r["charged_sold"]
            r["value_end"] = r["cost_end"] - r["charged_end"]
            for k in total:
                total[k] += r[k]
            rows.append({"kind": kind, **{k: money_float(r[k]) for k in total}})
        agrees = self.books.balance(tenant_id, company_id, GROSS, on) == total["cost_end"] and -self.books.balance(tenant_id, company_id, CHARGED, on) == total["charged_end"]
        return {"start": first, "end": on, "rows": rows, "total": {k: money_float(v) for k, v in total.items()}, "agrees": agrees}

    def add(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """Add an asset. `paid_from` is a cash or bank account when the purchase still has to go into the books, and empty when it is there already."""
        name, code = str(data.get("name") or "").strip(), str(data.get("code") or "").strip().upper()
        bought = day(data.get("bought"), "day it was bought")
        cost, salvage, opening = (round_money(data.get(k) or 0) for k in ("cost", "salvage", "opening"))
        method = str(data.get("method") or "SLM")
        life, rate = int(to_decimal(data.get("life") or 0)), to_decimal(data.get("rate") or 0)
        starts_on = bought
        if not name:
            raise ValueError("Enter what it is")
        if bought > today_iso():
            raise ValueError("The day it was bought is still to come")
        if cost <= 0 or not 0 <= salvage < cost:
            raise ValueError("Enter the cost, and a value at the end that is lower than the cost")
        if method not in ("SLM", "WDV"):
            raise ValueError("Choose how to charge it")
        if method == "SLM" and not 1 <= life <= 60:
            raise ValueError("Enter how many years it will last, from 1 to 60")
        if method == "WDV" and not 0 < rate < 100:
            raise ValueError("Enter the rate for a year, above 0 and below 100%")
        if data.get("opening_on"):
            starts_on = (_date(day(data["opening_on"], "day of your earlier books")) + dt.timedelta(days=1)).isoformat()
            if starts_on <= bought:
                raise ValueError("The day of your earlier books is before the asset was bought")
            if data.get("paid_from"):
                raise ValueError("An asset from your earlier books is paid for already. Choose that it is in the books")
        elif opening:
            raise ValueError("Enter the day up to which that depreciation was charged")
        if not 0 <= opening <= cost - salvage:
            raise ValueError("The depreciation so far is more than the cost less the value at the end")
        with self.db.transaction(tenant_id):
            taken = {r["asset_code"] for r in self.db.fetchall("SELECT asset_code FROM fin_fixed_assets WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))}
            if code in taken:
                raise ValueError(f"{code} is in the list already")
            code = code or next(c for c in (f"FA-{n:03d}" for n in range(1, len(taken) + 2)) if c not in taken)
            asset = self.finance.create_fixed_asset(tenant_id, company_id, code, name, str(data.get("kind") or "Other"), bought, float(cost), float(salvage), life or 1, method, float(rate), location=str(data.get("place") or "").strip())
            self.db.execute("INSERT INTO books_assets (asset_id, tenant_id, company_id, starts_on, opening) VALUES (?, ?, ?, ?, ?)", (asset["id"], tenant_id, company_id, starts_on, str(opening)))
            self.db.execute("UPDATE fin_fixed_assets SET accumulated_depreciation = ? WHERE tenant_id = ? AND id = ?", (str(opening), tenant_id, asset["id"]))
            if data.get("paid_from"):
                account = self.finance.money_account(tenant_id, company_id, "", str(data["paid_from"]))
                self.finance.post_journal_entry(
                    tenant_id, company_id, [{"account_code": GROSS, "debit": str(cost), "credit": 0}, {"account_code": account, "debit": 0, "credit": str(cost)}],
                    f"Bought {code} {name}", ref_type="fixed_asset", ref_id=asset["id"], entry_date=bought, actor_id=actor_id)
            self.audit.log(tenant_id, actor_id, "books.asset_added", "fin_fixed_asset", asset["id"], new_values={"code": code, "cost": str(cost)})
        return {"id": asset["id"], "code": code}

    # ── Depreciation ──────────────────────────────────────────────────────
    def _charge(self, tenant_id: str, company_id: str, a: Dict[str, Any], on: str, actor_id: str) -> Decimal:
        """Post what is missing up to a day. Each financial year gets its own part, dated 31 March when the year has ended."""
        total = ZERO
        ends = [f"{y}-03-31" for y in range(int(a["starts_on"][:4]), int(on[:4]) + 1) if a["starts_on"] <= f"{y}-03-31" < on]
        for end in ends + [on]:
            part = charged_by(a, end) - a["posted"]
            if part <= 0:
                continue
            j = self.finance.post_journal_entry(
                tenant_id, company_id, [{"account_code": COST, "debit": str(part), "credit": 0}, {"account_code": CHARGED, "debit": 0, "credit": str(part)}],
                f"Depreciation of {a['code']} {a['name']}", ref_type="depreciation", ref_id=a["id"], entry_date=end, actor_id=actor_id)
            a["posted"] += part
            total += part
            self.db.execute("UPDATE fin_fixed_assets SET accumulated_depreciation = ? WHERE tenant_id = ? AND id = ?", (str(a["posted"]), tenant_id, a["id"]))
            self.db.execute(
                "INSERT INTO fin_depreciation_entries (id, tenant_id, company_id, asset_id, period_date, amount, book_value_after, journal_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id("dep"), tenant_id, company_id, a["id"], end, str(part), str(a["cost"] - a["posted"]), j["id"], utc_now_iso()))
        return total

    def depreciate(self, tenant_id: str, company_id: str, on: str, actor_id: str) -> Dict[str, Any]:
        """Bring the depreciation of every asset up to a day, all or nothing. Doing it again for the same day posts nothing."""
        on = day(on, "last day")
        if on > today_iso():
            raise ValueError("Choose a day that is not still to come")
        total, count = ZERO, 0
        with self.db.transaction(tenant_id):
            for asset in self._assets(tenant_id, company_id):
                if asset["active"]:
                    part = self._charge(tenant_id, company_id, self._fresh(tenant_id, company_id, asset["id"]), on, actor_id)
                    total, count = total + part, count + bool(part)
        return {"on": on, "total": money_float(total), "assets": count}

    def _fresh(self, tenant_id: str, company_id: str, asset_id: str) -> Dict[str, Any]:
        self.db.lock_row("fin_fixed_assets", tenant_id, asset_id)
        found = self._assets(tenant_id, company_id, asset_id)
        if not found:
            raise KeyError("Asset not found")
        return found[0]

    # ── Sale or scrap ─────────────────────────────────────────────────────
    def dispose(self, tenant_id: str, company_id: str, asset_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """Take an asset out of the books. The price is compared with its value on that day, and the difference is a gain or a loss.

        `into` is the cash or bank account the money went to, or 'invoice' when a sales invoice was made: then the price moves out of sales.
        """
        on, price = day(data.get("on"), "day it left"), round_money(data.get("price") or 0)
        if on > today_iso():
            raise ValueError("Choose a day that is not still to come")
        if price < 0:
            raise ValueError("The price can't be below zero")
        with self.db.transaction(tenant_id):
            a = self._fresh(tenant_id, company_id, asset_id)
            if not a["active"]:
                raise ValueError(f"{a['code']} has left the books already")
            if on < a["starts_on"]:
                raise ValueError("That day is before the asset came into the books")
            self._charge(tenant_id, company_id, a, on, actor_id)
            if a["posted"] > charged_by(a, on):
                raise ValueError("Depreciation is in the books beyond that day already. Choose a later day")
            value = a["cost"] - a["posted"]
            gain = price - value
            lines = [{"account_code": GROSS, "debit": 0, "credit": str(a["cost"])}]
            if a["posted"]:
                lines.append({"account_code": CHARGED, "debit": str(a["posted"]), "credit": 0})
            if price:
                into = str(data.get("into") or "")
                lines.append({"account_code": SALES if into == "invoice" else self.finance.money_account(tenant_id, company_id, "", into or "1010"), "debit": str(price), "credit": 0})
            if gain > 0:
                lines.append({"account_code": GAIN, "debit": 0, "credit": str(gain)})
            elif gain < 0:
                if LOSS not in self.books.accounts(tenant_id, company_id):
                    self.finance.create_account(tenant_id, company_id, LOSS, "Loss on Sale of Assets", "expense")
                lines.append({"account_code": LOSS, "debit": str(-gain), "credit": 0})
            self.finance.post_journal_entry(tenant_id, company_id, lines, f"{'Sold' if price else 'Scrapped'} {a['code']} {a['name']}", ref_type="asset_sale", ref_id=asset_id, entry_date=on, actor_id=actor_id)
            self.db.execute("UPDATE fin_fixed_assets SET status = ? WHERE tenant_id = ? AND id = ?", ("disposed" if price else "scrapped", tenant_id, asset_id))
            self.db.execute("DELETE FROM books_assets WHERE tenant_id = ? AND asset_id = ?", (tenant_id, asset_id))
            self.db.execute("INSERT INTO books_assets (asset_id, tenant_id, company_id, starts_on, opening, sold_on, sold_for) VALUES (?, ?, ?, ?, ?, ?, ?)", (asset_id, tenant_id, company_id, a["starts_on"], str(a["opening"]), on, str(price)))
            self.audit.log(tenant_id, actor_id, "books.asset_removed", "fin_fixed_asset", asset_id, new_values={"on": on, "price": str(price), "value": str(value)})
        return {"code": a["code"], "value": money_float(value), "gain": money_float(gain)}
