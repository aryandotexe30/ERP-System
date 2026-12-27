from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.modules.fleet.common import (
    ACC_BANK, ACC_DRIVER, ACC_FASTAG, ACC_GST_CREDIT, ACC_PAPERS, ACC_REPAIRS, ACC_RUNNING, MONEY_ACCOUNTS, ZERO, amount_of, choice, new_id, number,
    past_date, plain, present, required, round_money, round_qty, text, to_decimal, today, utc_now_iso,
)
from packages.modules.fleet.registry import FUEL_UNITS, RegistryMixin

# kind -> (label, account, can GST be claimed back)
EXPENSE_KINDS = {
    "fuel": ("Fuel", ACC_RUNNING, False),
    "toll": ("Toll", ACC_RUNNING, False),
    "parking": ("Parking", ACC_RUNNING, False),
    "driver_allowance": ("Driver food and allowance", ACC_RUNNING, False),
    "loading": ("Loading and unloading", ACC_RUNNING, True),
    "fine": ("Fine or challan", ACC_RUNNING, False),
    "repair": ("Repair and service", ACC_REPAIRS, True),
    "tyres": ("Tyres", ACC_REPAIRS, True),
    "insurance": ("Insurance", ACC_PAPERS, True),
    "permit_tax": ("Permit, tax and papers", ACC_PAPERS, True),
    "other": ("Other", ACC_RUNNING, True),
}
PAID_FROM = {"cash": MONEY_ACCOUNTS["cash"], "bank": ACC_BANK, "fastag": ACC_FASTAG, "driver": ACC_DRIVER}
GST_RATES = ("0", "5", "12", "18", "28", "40")
LOW_MILEAGE = Decimal("0.85")  # of what is normal for the vehicle


class MoneyMixin(RegistryMixin):
    """Fuel, tolls and every other cost, FASTag, and each driver's advance account."""

    # ── Costs ──────────────────────────────────────────────────────────────
    def list_expenses(self, tid: str, cid: str, trip_id: Optional[str] = None, vehicle_id: Optional[str] = None) -> List[Dict[str, Any]]:
        where = {"company_id": cid, **({"trip_id": trip_id} if trip_id else {}), **({"vehicle_id": vehicle_id} if vehicle_id else {})}
        vehicles = {v["id"]: v["reg_no"] for v in self._rows("fleet_vehicles", tid, company_id=cid)}
        drivers = {d["id"]: d["name"] for d in self._rows("fleet_drivers", tid, company_id=cid)}
        trips = {t["id"]: t["trip_no"] for t in self._rows("fleet_trips", tid, company_id=cid)}
        return [{
            **present(e), "label": EXPENSE_KINDS[e["kind"]][0], "reg_no": vehicles.get(e["vehicle_id"], ""),
            "driver_name": drivers.get(e["driver_id"], ""), "trip_no": trips.get(e["trip_id"], ""),
        } for e in self._rows("fleet_expenses", tid, "spent_on DESC, created_at DESC, expense_no DESC", **where)]

    def add_expense(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        if data.get("kind") == "fuel":
            raise ValueError("Record fuel with its litres and odometer, so the mileage can be checked")
        with self.db.transaction(tid):
            expense = self._spend(tid, cid, data, actor)
        return self._announce(tid, expense)

    def _announce(self, tid: str, expense: Dict[str, Any]) -> Dict[str, Any]:
        self.events.publish(events_schema.FLEET_EXPENSE_LOGGED, expense, tenant_id=tid)
        return expense

    def _spend(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Record one cost and post it. A cost on a trip takes the trip's vehicle and driver."""
        required(data, kind="what for", amount="amount", paid_from="paid from")
        kind = choice(data["kind"], "What for", tuple(EXPENSE_KINDS))
        label, account, gst_allowed = EXPENSE_KINDS[kind]
        paid_from = choice(data["paid_from"], "Paid from", (*PAID_FROM, "supplier"))
        amount = amount_of(data["amount"])
        day = past_date(data.get("spent_on"), "Date")
        rate = str(data.get("gst_rate") or "0")
        choice(rate, "GST", GST_RATES)
        if rate != "0" and not gst_allowed:
            raise ValueError(f"GST cannot be claimed back on this kind of cost: {label.lower()}")
        tax = round_money(amount * to_decimal(rate) / 100)

        trip = self._get("fleet_trips", tid, cid, data["trip_id"], "Trip", lock=True) if data.get("trip_id") else None
        if trip and trip["status"] == "cancelled":
            raise ValueError(f"{trip['trip_no']} was cancelled")
        if not trip:
            required(data, vehicle_id="vehicle")
        vehicle = self._get("fleet_vehicles", tid, cid, trip["vehicle_id"] if trip else data["vehicle_id"], "Vehicle")
        driver_id = trip["driver_id"] if trip else data.get("driver_id") or None
        if paid_from == "driver":
            if not driver_id:
                raise ValueError("Choose the driver who paid")
            if trip and trip["status"] == "settled":
                raise ValueError(f"The driver's money for {trip['trip_no']} is already settled. Record this without the trip")
        if driver_id:
            self._get("fleet_drivers", tid, cid, driver_id, "Driver", lock=True)
        if paid_from == "fastag" and kind not in ("toll", "parking", "fuel"):
            raise ValueError("FASTag pays only for toll, parking and fuel")

        expense_id, expense_no = new_id("fex"), self._next(tid, cid, "VEX")
        note = text(data.get("note"), 300)
        description = f"{expense_no} {label}, {vehicle['reg_no']}" + (f", {trip['trip_no']}" if trip else "")
        vendor: Dict[str, Any] = {}
        bill: Dict[str, Any] = {}
        journal_id = None
        if paid_from == "supplier":
            required(data, vendor_id="supplier")
            vendor = self._pick(self._vendors(tid, cid), data["vendor_id"], "Supplier")
            self._ensure_accounts(tid, cid)
            bill = self.finance.create_ap_bill(
                tid, cid, vendor["id"], vendor["name"], [{"description": description, "qty": 1, "unit_cost": float(amount), "tax_rate": float(rate), "account_code": account}],
                bill_date=day, vendor_invoice_no=text(data.get("bill_ref"), 60), ref_type="fleet_expense", ref_id=expense_id, actor_id=actor,
            )
            journal_id = bill.get("journal_id")
        else:
            entries = [(account, amount), (ACC_GST_CREDIT, tax), (PAID_FROM[paid_from], -(amount + tax))]
            journal_id = self._journal(tid, cid, entries, description, ("fleet_expense", expense_id), day, actor)
        self._insert("fleet_expenses", {
            "id": expense_id, "tenant_id": tid, "company_id": cid, "expense_no": expense_no, "kind": kind, "vehicle_id": vehicle["id"],
            "trip_id": trip["id"] if trip else None, "driver_id": driver_id, "amount": amount, "tax_amount": tax, "spent_on": day, "paid_from": paid_from,
            "vendor_id": vendor.get("id"), "vendor_name": vendor.get("name", ""), "bill_ref": text(data.get("bill_ref"), 60), "bill_id": bill.get("id"),
            "journal_id": journal_id, "note": note, "created_by": actor, "created_at": utc_now_iso(),
        })
        self._log(tid, actor, "expense_added", "fleet_expenses", expense_id, {"expense_no": expense_no, "kind": kind, "amount": str(amount), "paid_from": paid_from})
        return {**present(self._get("fleet_expenses", tid, cid, expense_id, "Cost")), "label": label, "reg_no": vehicle["reg_no"], "trip_no": trip["trip_no"] if trip else ""}

    def void_expense(self, tid: str, cid: str, expense_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Take back a wrong entry by posting its opposite today."""
        required(data, reason="reason")
        with self.db.transaction(tid):
            expense = self._get("fleet_expenses", tid, cid, expense_id, "Cost", lock=True)
            if expense["status"] != "posted":
                raise ValueError(f"{expense['expense_no']} was already taken back")
            if expense["paid_from"] == "supplier":
                raise ValueError(f"This is a bill from {expense['vendor_name']} in Accounts. Ask them for a credit note instead of removing it here")
            trip = self._get("fleet_trips", tid, cid, expense["trip_id"], "Trip", lock=True) if expense["trip_id"] else None
            if trip and trip["status"] == "settled" and expense["paid_from"] == "driver":
                raise ValueError(f"The driver's money for {trip['trip_no']} is already settled")
            amount, tax = to_decimal(expense["amount"]), to_decimal(expense["tax_amount"])
            entries = [(PAID_FROM[expense["paid_from"]], amount + tax), (EXPENSE_KINDS[expense["kind"]][1], -amount), (ACC_GST_CREDIT, -tax)]
            journal_id = self._journal(tid, cid, entries, f"{expense['expense_no']} taken back: {text(data['reason'], 200)}", ("fleet_expense", expense_id), today(), actor)
            self._update("fleet_expenses", tid, expense_id, {"status": "voided", "void_journal_id": journal_id, "void_reason": text(data["reason"], 300)})
            for fill in self._rows("fleet_fuel", tid, expense_id=expense_id):
                vehicle = self._get("fleet_vehicles", tid, cid, expense["vehicle_id"], "Vehicle", lock=True)
                self._update("fleet_fuel", tid, fill["id"], {"status": "voided"})
                self._drop_reading(tid, vehicle, ("fuel", fill["id"]))
            self._log(tid, actor, "expense_voided", "fleet_expenses", expense_id, {"reason": text(data["reason"], 300)})
        return present(self._get("fleet_expenses", tid, cid, expense_id, "Cost"))

    # ── Fuel ───────────────────────────────────────────────────────────────
    def add_fuel(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """A fill with its odometer reading. Give the rate or the amount; the other is worked out."""
        required(data, quantity="quantity", odometer="odometer", paid_from="paid from")
        quantity = round_qty(number(data["quantity"], "Quantity", exclusive=True))
        if not data.get("amount") and not data.get("rate"):
            raise ValueError("Please fill in: amount or rate")
        amount = amount_of(data["amount"]) if data.get("amount") else round_money(quantity * number(data["rate"], "Rate", exclusive=True))
        with self.db.transaction(tid):
            trip = self._get("fleet_trips", tid, cid, data["trip_id"], "Trip") if data.get("trip_id") else None
            if not trip:
                required(data, vehicle_id="vehicle")
            vehicle = self._get("fleet_vehicles", tid, cid, trip["vehicle_id"] if trip else data["vehicle_id"], "Vehicle", lock=True)
            tank, unit = to_decimal(vehicle["tank_size"]), FUEL_UNITS[vehicle["fuel_type"]]
            if tank and quantity > tank * Decimal("1.05"):
                raise ValueError(f"{plain(quantity)} {unit} is more than the {plain(tank)} {unit} tank of {vehicle['reg_no']}. Check the bill")
            driver_id = data.get("driver_id") or (vehicle["driver_id"] if data["paid_from"] == "driver" else None)
            expense = self._spend(tid, cid, {**data, "kind": "fuel", "driver_id": driver_id, "amount": amount, "gst_rate": None, "spent_on": data.get("filled_on"),
                                             "note": data.get("note") or data.get("station")}, actor)
            fuel_id = new_id("ful")
            odometer = self._record_reading(tid, vehicle, expense["spent_on"], data["odometer"], ("fuel", fuel_id), bool(data.get("confirm_odometer")))
            self._insert("fleet_fuel", {
                "id": fuel_id, "tenant_id": tid, "company_id": cid, "vehicle_id": vehicle["id"], "expense_id": expense["id"], "segment": vehicle["segment"],
                "filled_on": expense["spent_on"], "odometer": odometer, "quantity": quantity, "rate": round_money(amount / quantity),
                "full_tank": bool(data.get("full_tank", True)), "station": text(data.get("station"), 100), "created_at": utc_now_iso(),
            })
        self._announce(tid, expense)
        return next(f for f in self.list_fuel(tid, cid, vehicle["id"]) if f["id"] == fuel_id)

    def list_fuel(self, tid: str, cid: str, vehicle_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Fills, newest first. Mileage is measured from one full tank to the next."""
        vehicles = {v["id"]: v for v in self._rows("fleet_vehicles", tid, company_id=cid)}
        money = {e["id"]: e for e in self._rows("fleet_expenses", tid, company_id=cid, kind="fuel")}
        where = {"company_id": cid, "status": "posted", **({"vehicle_id": vehicle_id} if vehicle_id else {})}
        by_vehicle: Dict[str, List[Dict[str, Any]]] = {}
        for row in self._rows("fleet_fuel", tid, **where):
            by_vehicle.setdefault(row["vehicle_id"], []).append(row)
        out: List[Dict[str, Any]] = []
        for vid, fills in by_vehicle.items():
            vehicle = vehicles[vid]
            fills.sort(key=lambda f: (f["segment"], to_decimal(f["odometer"]), f["filled_on"], f["created_at"]))
            measured = self._mileages(fills)
            normal = to_decimal(vehicle["expected_mileage"]) or self._average(measured.values())
            for f in fills:
                km, used = measured.get(f["id"], (ZERO, ZERO))
                mileage = km / used if used else None
                cost = money[f["expense_id"]]
                out.append({
                    **present(f), "reg_no": vehicle["reg_no"], "unit": FUEL_UNITS[vehicle["fuel_type"]], "amount": float(cost["amount"]), "paid_from": cost["paid_from"],
                    "vendor_name": cost["vendor_name"], "expense_no": cost["expense_no"], "trip_id": cost["trip_id"], "km": float(km), "used": float(used),
                    "mileage": round(float(mileage), 2) if mileage else None, "normal": round(float(normal), 2) if normal else None,
                    "low": bool(mileage and normal and mileage < normal * LOW_MILEAGE),
                })
        return sorted(out, key=lambda f: (f["filled_on"], f["created_at"], f["odometer"]), reverse=True)

    @staticmethod
    def _mileages(fills: List[Dict[str, Any]]) -> Dict[str, Any]:
        """fill id -> (km, fuel used) for each full tank that follows another full tank."""
        out: Dict[str, Any] = {}
        start: Optional[Dict[str, Any]] = None
        used = ZERO
        for f in fills:
            if start and start["segment"] != f["segment"]:
                start = None
            used += to_decimal(f["quantity"])
            if f["full_tank"]:
                km = to_decimal(f["odometer"]) - to_decimal(start["odometer"]) if start else ZERO
                if km > 0:
                    out[f["id"]] = (km, used)
                start, used = f, ZERO
        return out

    @staticmethod
    def _average(pairs: Any) -> Decimal:
        pairs = list(pairs)
        used = sum((u for _, u in pairs), ZERO)
        return sum((k for k, _ in pairs), ZERO) / used if used else ZERO

    # ── Drivers' money ─────────────────────────────────────────────────────
    def driver_balances(self, tid: str, cid: str, trip_id: Optional[str] = None) -> Dict[str, Decimal]:
        """What each driver still holds of the company's money. Below zero, the company owes the driver."""
        where = {"company_id": cid, **({"trip_id": trip_id} if trip_id else {})}
        out: Dict[str, Decimal] = {}
        for m in self._rows("fleet_driver_money", tid, **where):
            out[m["driver_id"]] = out.get(m["driver_id"], ZERO) + (-1 if m["kind"] == "returned" else 1) * to_decimal(m["amount"])
        for e in self._rows("fleet_expenses", tid, paid_from="driver", status="posted", **where):
            out[e["driver_id"]] = out.get(e["driver_id"], ZERO) - to_decimal(e["amount"]) - to_decimal(e["tax_amount"])
        return out

    def driver_account(self, tid: str, cid: str, driver_id: str) -> List[Dict[str, Any]]:
        """Every entry in a driver's account, newest first, with the balance after it."""
        self._get("fleet_drivers", tid, cid, driver_id, "Driver")
        trips = {t["id"]: t["trip_no"] for t in self._rows("fleet_trips", tid, company_id=cid)}
        words = {"advance": "Advance given", "returned": "Money returned", "paid": "Paid to driver"}
        rows = [{"day": m["happened_on"], "at": (m["created_at"], 0 if m["kind"] == "advance" else 2), "what": words[m["kind"]], "note": m["note"], "trip_id": m["trip_id"],
                 "amount": (-1 if m["kind"] == "returned" else 1) * to_decimal(m["amount"])} for m in self._rows("fleet_driver_money", tid, driver_id=driver_id)]
        rows += [{"day": e["spent_on"], "at": (e["created_at"], 1), "what": EXPENSE_KINDS[e["kind"]][0], "note": e["note"], "trip_id": e["trip_id"],
                  "amount": -to_decimal(e["amount"]) - to_decimal(e["tax_amount"])} for e in self._rows("fleet_expenses", tid, driver_id=driver_id, paid_from="driver", status="posted")]
        balance = ZERO
        rows.sort(key=lambda r: (r["day"], r["at"]))
        for r in rows:
            balance += r["amount"]
            del r["at"]
            r.update(balance=float(balance), amount=float(r["amount"]), trip_no=trips.get(r["trip_id"], ""))
        return rows[::-1]

    def driver_money(self, tid: str, cid: str, driver_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Give an advance, take money back, or pay the driver what they are owed."""
        with self.db.transaction(tid):
            trip = self._get("fleet_trips", tid, cid, data["trip_id"], "Trip", lock=True) if data.get("trip_id") else None
            if trip and (trip["driver_id"] != driver_id or trip["status"] not in ("planned", "on_road", "completed")):
                raise ValueError(f"Money for {trip['trip_no']} can no longer be given or taken back here")
            self._move_driver_money(tid, cid, driver_id, data, actor)
        return self._driver(tid, cid, driver_id)

    def _move_driver_money(self, tid: str, cid: str, driver_id: str, data: Dict[str, Any], actor: str) -> None:
        required(data, amount="amount")
        kind = choice(data.get("kind"), "What happened", ("advance", "returned", "paid"))
        via = choice(data.get("via") or "cash", "Paid by", tuple(MONEY_ACCOUNTS))
        amount = amount_of(data["amount"])
        driver = self._get("fleet_drivers", tid, cid, driver_id, "Driver", lock=True)
        if driver["status"] != "active":
            raise ValueError(f"{driver['name']} has left")
        balance = self.driver_balances(tid, cid).get(driver_id, ZERO)
        if kind == "returned" and amount > balance:
            raise ValueError(f"{driver['name']} holds only ₹{plain(max(balance, ZERO))}")
        if kind == "paid" and amount > -balance:
            raise ValueError(f"You owe {driver['name']} only ₹{plain(max(-balance, ZERO))}. To give more, record an advance")
        row_id, day = new_id("fdm"), past_date(data.get("happened_on"), "Date")
        signed = -amount if kind == "returned" else amount
        words = {"advance": "Advance to", "returned": "Advance returned by", "paid": "Paid back to"}[kind]
        journal_id = self._journal(tid, cid, [(ACC_DRIVER, signed), (MONEY_ACCOUNTS[via], -signed)], f"{words} {driver['name']}", ("fleet_driver_money", row_id), day, actor)
        self._insert("fleet_driver_money", {
            "id": row_id, "tenant_id": tid, "company_id": cid, "driver_id": driver_id, "trip_id": data.get("trip_id") or None, "kind": kind, "amount": amount,
            "via": via, "happened_on": day, "journal_id": journal_id, "note": text(data.get("note"), 300), "created_by": actor, "created_at": utc_now_iso(),
        })
        self._log(tid, actor, f"driver_{kind}", "fleet_drivers", driver_id, {"amount": str(amount), "via": via})

    # ── FASTag ─────────────────────────────────────────────────────────────
    def fastag(self, tid: str, cid: str) -> Dict[str, Any]:
        recharges = self._rows("fleet_tag_recharges", tid, "happened_on DESC, created_at DESC", company_id=cid)
        spent = sum((to_decimal(e["amount"]) + to_decimal(e["tax_amount"]) for e in self._rows("fleet_expenses", tid, company_id=cid, paid_from="fastag", status="posted")), ZERO)
        return {"balance": float(sum((to_decimal(r["amount"]) for r in recharges), ZERO) - spent), "recharges": [present(r) for r in recharges]}

    def recharge_fastag(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, amount="amount")
        amount, day = amount_of(data["amount"]), past_date(data.get("happened_on"), "Date")
        via = choice(data.get("via") or "bank", "Paid by", tuple(MONEY_ACCOUNTS))
        with self.db.transaction(tid):
            row_id = new_id("ftg")
            journal_id = self._journal(tid, cid, [(ACC_FASTAG, amount), (MONEY_ACCOUNTS[via], -amount)], "FASTag recharge", ("fleet_fastag", row_id), day, actor)
            self._insert("fleet_tag_recharges", {
                "id": row_id, "tenant_id": tid, "company_id": cid, "amount": amount, "via": via, "happened_on": day, "journal_id": journal_id,
                "note": text(data.get("note"), 300), "created_by": actor, "created_at": utc_now_iso(),
            })
            self._log(tid, actor, "fastag_recharged", "fleet_tag_recharges", row_id, {"amount": str(amount)})
        return self.fastag(tid, cid)
