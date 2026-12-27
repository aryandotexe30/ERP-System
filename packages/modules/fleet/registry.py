from __future__ import annotations

import base64
import binascii
import datetime as dt
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.fleet.common import (
    ZERO, FleetBase, choice, days_until, iso_date, new_id, number, past_date, plain, present, required, round_qty, say_day, text, to_decimal, today,
    utc_now_iso, whole,
)

VEHICLE_KINDS = ("truck", "trailer", "tanker", "mini_truck", "pickup", "van", "three_wheeler", "two_wheeler", "car", "bus", "other")
FUEL_TYPES = ("diesel", "petrol", "cng", "electric")
FUEL_UNITS = {"diesel": "L", "petrol": "L", "cng": "kg", "electric": "kWh"}

VEHICLE_PAPERS = {
    "registration": "Registration (RC)", "insurance": "Insurance", "fitness": "Fitness certificate", "permit": "State permit",
    "national_permit": "National permit", "pollution": "Pollution (PUC)", "road_tax": "Road tax", "other": "Other paper",
}
DRIVER_PAPERS = {"licence": "Driving licence", "medical": "Medical certificate", "badge": "Transport badge", "other": "Other paper"}
PAPERS = {"vehicle": VEHICLE_PAPERS, "driver": DRIVER_PAPERS}
# A vehicle or driver may not go out while one of these is expired.
NEEDED_ON_ROAD = {"vehicle": ("registration", "insurance", "fitness", "permit", "national_permit", "pollution", "road_tax"), "driver": ("licence",)}
# Reminded about while nothing is recorded.
EXPECTED = {"vehicle": ("insurance", "pollution"), "driver": ("licence",)}

FILE_TYPES = {"application/pdf": b"%PDF", "image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG"}
MAX_FILE = 5 * 1024 * 1024


class RegistryMixin(FleetBase):
    """Vehicles, drivers, who drives what, odometer readings and papers."""

    # ── Vehicles ───────────────────────────────────────────────────────────
    def list_vehicles(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        drivers = {d["id"]: d for d in self._rows("fleet_drivers", tid, company_id=cid)}
        trips = {t["vehicle_id"]: t for t in self._rows("fleet_trips", tid, company_id=cid, status="on_road")}
        jobs = {j["vehicle_id"]: j for j in self._rows("fleet_jobs", tid, company_id=cid, status="open") if j["off_road"]}
        out = []
        for v in self._rows("fleet_vehicles", tid, "reg_no", company_id=cid):
            trip, job = trips.get(v["id"]), jobs.get(v["id"])
            out.append({
                **present(v), "fuel_unit": FUEL_UNITS[v["fuel_type"]], "driver_name": drivers.get(v["driver_id"], {}).get("name", ""),
                "state": "retired" if v["status"] != "active" else "on_road" if trip else "in_workshop" if job else "available",
                "trip_id": trip["id"] if trip else None, "trip_no": trip["trip_no"] if trip else "", "trip_to": trip["destination"] if trip else "",
                "trip_driver": drivers.get(trip["driver_id"], {}).get("name", "") if trip else "",
                "job_id": job["id"] if job else None, "job_problem": job["problem"] if job else "",
            })
        return out

    def _vehicle_values(self, data: Dict[str, Any]) -> Dict[str, Any]:
        required(data, reg_no="registration number", kind="type", fuel_type="fuel")
        reg_no = re.sub(r"[\s\-.]", "", text(data["reg_no"])).upper()
        if not re.fullmatch(r"[A-Z0-9]{4,14}", reg_no) or not re.search(r"\d", reg_no):
            raise ValueError("The registration number should look like MH 12 AB 1234")
        return {
            "reg_no": reg_no, "model": text(data.get("model"), 100), "kind": choice(data["kind"], "Type", VEHICLE_KINDS),
            "ownership": choice(data.get("ownership") or "own", "Ownership", ("own", "leased", "hired")), "owner_name": text(data.get("owner_name"), 100),
            "fuel_type": choice(data["fuel_type"], "Fuel", FUEL_TYPES), "capacity_kg": number(data.get("capacity_kg"), "Load capacity"),
            "tank_size": number(data.get("tank_size"), "Tank size"), "expected_mileage": number(data.get("expected_mileage"), "Expected mileage"),
            "chassis_no": text(data.get("chassis_no"), 40).upper(), "engine_no": text(data.get("engine_no"), 40).upper(),
            "bought_on": iso_date(data["bought_on"], "Bought on") if data.get("bought_on") else None, "notes": text(data.get("notes")),
        }

    def create_vehicle(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        values = self._vehicle_values(data)
        odometer, read_on = round_qty(number(data.get("odometer"), "Odometer")), past_date(data.get("odometer_on"), "Odometer read on")
        with self.db.transaction(tid):
            self._refuse_duplicate(tid, cid, values["reg_no"])
            vehicle_id = new_id("veh")
            self._insert("fleet_vehicles", {"id": vehicle_id, "tenant_id": tid, "company_id": cid, **values, "odometer": odometer, "created_at": utc_now_iso()})
            self._add_reading(tid, vehicle_id, 1, read_on, odometer, ("opening", vehicle_id))
            self._log(tid, actor, "vehicle_added", "fleet_vehicles", vehicle_id, {"reg_no": values["reg_no"]})
            if data.get("driver_id"):
                self._assign(tid, cid, vehicle_id, data["driver_id"], today(), actor)
        return self._vehicle(tid, cid, vehicle_id)

    def update_vehicle(self, tid: str, cid: str, vehicle_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            old = self._get("fleet_vehicles", tid, cid, vehicle_id, "Vehicle", lock=True)
            values = self._vehicle_values({**old, **data})
            if values["reg_no"] != old["reg_no"]:
                self._refuse_duplicate(tid, cid, values["reg_no"])
            self._update("fleet_vehicles", tid, vehicle_id, values)
            self._log(tid, actor, "vehicle_changed", "fleet_vehicles", vehicle_id, {k: str(v) for k, v in values.items() if str(v) != str(old[k])})
        return self._vehicle(tid, cid, vehicle_id)

    def correct_odometer(self, tid: str, cid: str, vehicle_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """For a replaced meter or a wrong reading. Distances are never measured across the correction."""
        required(data, odometer="odometer", reason="reason")
        value = round_qty(number(data["odometer"], "Odometer"))
        with self.db.transaction(tid):
            vehicle = self._get("fleet_vehicles", tid, cid, vehicle_id, "Vehicle", lock=True)
            if self._rows("fleet_trips", tid, vehicle_id=vehicle_id, status="on_road"):
                raise ValueError("Finish the trip that is on the road first")
            segment = int(vehicle["segment"]) + 1
            self._update("fleet_vehicles", tid, vehicle_id, {"segment": segment, "odometer": value})
            self._add_reading(tid, vehicle_id, segment, today(), value, ("opening", vehicle_id))
            for plan in self._rows("fleet_service_plans", tid, vehicle_id=vehicle_id, status="active"):
                # Keep the distance already run since each service.
                run = to_decimal(vehicle["odometer"]) - to_decimal(plan["last_done_km"])
                self._update("fleet_service_plans", tid, plan["id"], {"last_done_km": value - run})
            self._log(tid, actor, "odometer_corrected", "fleet_vehicles", vehicle_id, {"odometer": str(value), "reason": text(data["reason"])}, {"odometer": vehicle["odometer"]})
        return self._vehicle(tid, cid, vehicle_id)

    def retire_vehicle(self, tid: str, cid: str, vehicle_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Stop using a vehicle, or bring it back with active=true."""
        active = bool(data.get("active"))
        with self.db.transaction(tid):
            vehicle = self._get("fleet_vehicles", tid, cid, vehicle_id, "Vehicle", lock=True)
            if not active:
                busy = [t for s in ("on_road", "planned") for t in self._rows("fleet_trips", tid, vehicle_id=vehicle_id, status=s)]
                if busy:
                    raise ValueError(f"{vehicle['reg_no']} still has trip {busy[0]['trip_no']}. Finish or cancel it first")
                self._end_assignments(tid, today(), vehicle_id=vehicle_id)
            self._update("fleet_vehicles", tid, vehicle_id, {"status": "active" if active else "retired", **({} if active else {"driver_id": None})})
            self._log(tid, actor, "vehicle_back" if active else "vehicle_retired", "fleet_vehicles", vehicle_id)
        return self._vehicle(tid, cid, vehicle_id)

    def _refuse_duplicate(self, tid: str, cid: str, reg_no: str) -> None:
        if self._rows("fleet_vehicles", tid, company_id=cid, reg_no=reg_no):
            raise ValueError(f"{reg_no} is already in your list")

    def _vehicle(self, tid: str, cid: str, vehicle_id: str) -> Dict[str, Any]:
        return self._pick(self.list_vehicles(tid, cid), vehicle_id, "Vehicle")

    # ── Odometer ───────────────────────────────────────────────────────────
    def _add_reading(self, tid: str, vehicle_id: str, segment: int, day: str, value: Decimal, source: Tuple[str, str]) -> None:
        self._insert("fleet_readings", {
            "id": new_id("rdg"), "tenant_id": tid, "vehicle_id": vehicle_id, "segment": segment, "day": day, "odometer": value,
            "source_type": source[0], "source_id": source[1], "created_at": utc_now_iso(),
        })

    def _record_reading(self, tid: str, vehicle: Dict[str, Any], day: str, raw: Any, source: Tuple[str, str], confirmed: bool) -> Decimal:
        """Check a reading against the ones around it, then store it. Call with the vehicle locked."""
        value = round_qty(number(raw, "Odometer", exclusive=True))
        rows = self._rows("fleet_readings", tid, vehicle_id=vehicle["id"], segment=vehicle["segment"])
        before = [r for r in rows if r["day"] < day]
        after = [r for r in rows if r["day"] > day]
        low = max(before, key=lambda r: to_decimal(r["odometer"]), default=None)
        high = min(after, key=lambda r: to_decimal(r["odometer"]), default=None)
        if low and value < to_decimal(low["odometer"]):
            raise ValueError(f"The odometer already read {plain(low['odometer'])} km on {say_day(low['day'])}. Check the number")
        if high and value > to_decimal(high["odometer"]):
            raise ValueError(f"The odometer read only {plain(high['odometer'])} km on {say_day(high['day'])}. Check the number or the date")
        last = max((r for r in rows if r["day"] <= day), key=lambda r: (to_decimal(r["odometer"]), r["day"]), default=None)
        if last and not confirmed:
            jump = value - to_decimal(last["odometer"])
            days = (dt.date.fromisoformat(day) - dt.date.fromisoformat(last["day"])).days
            if jump > 1000 * (days + 1) + 500:
                raise ValueError(f"That is {plain(jump)} km more than the last reading of {plain(last['odometer'])} km. If it is right, save again to confirm")
        self._add_reading(tid, vehicle["id"], int(vehicle["segment"]), day, value, source)
        self._refresh_odometer(tid, vehicle)
        return value

    def _drop_reading(self, tid: str, vehicle: Dict[str, Any], source: Tuple[str, str]) -> None:
        self.db.execute("DELETE FROM fleet_readings WHERE tenant_id = ? AND source_type = ? AND source_id = ?", (tid, *source))
        self._refresh_odometer(tid, vehicle)

    def _refresh_odometer(self, tid: str, vehicle: Dict[str, Any]) -> None:
        rows = self._rows("fleet_readings", tid, vehicle_id=vehicle["id"], segment=vehicle["segment"])
        self._update("fleet_vehicles", tid, vehicle["id"], {"odometer": max((to_decimal(r["odometer"]) for r in rows), default=ZERO)})

    # ── Drivers ────────────────────────────────────────────────────────────
    def list_drivers(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        on_road = {t["driver_id"]: t for t in self._rows("fleet_trips", tid, company_id=cid, status="on_road")}
        vehicles = {v["driver_id"]: v["reg_no"] for v in self._rows("fleet_vehicles", tid, company_id=cid, status="active") if v["driver_id"]}
        balances = self.driver_balances(tid, cid)
        papers = {(d["owner_id"]): d for d in self.list_documents(tid, cid) if d["kind"] == "licence"}
        return [{
            **d, "vehicle_reg": vehicles.get(d["id"], ""), "balance": float(balances.get(d["id"], ZERO)),
            "state": "left" if d["status"] == "left" else "on_road" if d["id"] in on_road else "available",
            "trip_id": on_road[d["id"]]["id"] if d["id"] in on_road else None, "licence_expires": papers.get(d["id"], {}).get("expires_on"),
        } for d in self._rows("fleet_drivers", tid, "name", company_id=cid)]

    def _driver(self, tid: str, cid: str, driver_id: str) -> Dict[str, Any]:
        return self._pick(self.list_drivers(tid, cid), driver_id, "Driver")

    def _driver_values(self, tid: str, cid: str, data: Dict[str, Any], driver_id: str = "") -> Dict[str, Any]:
        required(data, name="name", phone="phone")
        phone = re.sub(r"[\s\-]", "", text(data["phone"], 20))
        if not re.fullmatch(r"\+?\d{8,15}", phone):
            raise ValueError("The phone number should have 10 digits")
        user_id = data.get("user_id") or None
        if user_id:
            if not self.auth.get_user(tid, user_id):
                raise KeyError("Login not found")
            if any(d["id"] != driver_id for d in self._rows("fleet_drivers", tid, company_id=cid, user_id=user_id)):
                raise ValueError("That login already belongs to another driver")
        return {
            "name": text(data["name"], 100), "phone": phone, "licence_no": text(data.get("licence_no"), 30).upper(), "licence_class": text(data.get("licence_class"), 30).upper(),
            "user_id": user_id, "joined_on": iso_date(data["joined_on"], "Joined on") if data.get("joined_on") else None,
            "emergency_contact": text(data.get("emergency_contact"), 100), "notes": text(data.get("notes")),
        }

    def create_driver(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            values = self._driver_values(tid, cid, data)
            driver_id = new_id("drv")
            self._insert("fleet_drivers", {"id": driver_id, "tenant_id": tid, "company_id": cid, **values, "created_at": utc_now_iso()})
            self._log(tid, actor, "driver_added", "fleet_drivers", driver_id, {"name": values["name"]})
            if data.get("licence_expires"):
                self._add_document(tid, cid, "driver", driver_id, {"kind": "licence", "number": values["licence_no"], "expires_on": data["licence_expires"]}, actor)
        return self._driver(tid, cid, driver_id)

    def update_driver(self, tid: str, cid: str, driver_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            old = self._get("fleet_drivers", tid, cid, driver_id, "Driver", lock=True)
            values = self._driver_values(tid, cid, {**old, **data}, driver_id)
            self._update("fleet_drivers", tid, driver_id, values)
            self._log(tid, actor, "driver_changed", "fleet_drivers", driver_id, {k: str(v) for k, v in values.items() if str(v) != str(old[k])})
        return self._driver(tid, cid, driver_id)

    def set_driver_status(self, tid: str, cid: str, driver_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Mark a driver as left, or bring them back with active=true."""
        active = bool(data.get("active"))
        with self.db.transaction(tid):
            driver = self._get("fleet_drivers", tid, cid, driver_id, "Driver", lock=True)
            if not active:
                busy = [t for s in ("on_road", "planned") for t in self._rows("fleet_trips", tid, driver_id=driver_id, status=s)]
                if busy:
                    raise ValueError(f"{driver['name']} still has trip {busy[0]['trip_no']}. Finish or change it first")
                balance = self.driver_balances(tid, cid).get(driver_id, ZERO)
                if balance:
                    raise ValueError(f"Settle ₹{plain(abs(balance))} with {driver['name']} first")
                self._end_assignments(tid, today(), driver_id=driver_id)
                self.db.execute("UPDATE fleet_vehicles SET driver_id = NULL WHERE tenant_id = ? AND driver_id = ?", (tid, driver_id))
            self._update("fleet_drivers", tid, driver_id, {"status": "active" if active else "left"})
            self._log(tid, actor, "driver_back" if active else "driver_left", "fleet_drivers", driver_id)
        return self._driver(tid, cid, driver_id)

    # ── Who usually drives what ────────────────────────────────────────────
    def assign_driver(self, tid: str, cid: str, vehicle_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Give a vehicle its usual driver, or none when driver_id is empty."""
        with self.db.transaction(tid):
            vehicle = self._get("fleet_vehicles", tid, cid, vehicle_id, "Vehicle", lock=True)
            if vehicle["status"] != "active":
                raise ValueError(f"{vehicle['reg_no']} is no longer in use")
            self._assign(tid, cid, vehicle_id, data.get("driver_id") or None, past_date(data.get("from_date"), "From"), actor)
        return self._vehicle(tid, cid, vehicle_id)

    def _assign(self, tid: str, cid: str, vehicle_id: str, driver_id: Optional[str], day: str, actor: str) -> None:
        if driver_id and self._get("fleet_drivers", tid, cid, driver_id, "Driver", lock=True)["status"] != "active":
            raise ValueError("That driver has left")
        self._end_assignments(tid, day, vehicle_id=vehicle_id)
        if driver_id:
            self._end_assignments(tid, day, driver_id=driver_id)
            self.db.execute("UPDATE fleet_vehicles SET driver_id = NULL WHERE tenant_id = ? AND driver_id = ?", (tid, driver_id))
            self._insert("fleet_assignments", {"id": new_id("asg"), "tenant_id": tid, "vehicle_id": vehicle_id, "driver_id": driver_id, "from_date": day, "created_at": utc_now_iso()})
        self._update("fleet_vehicles", tid, vehicle_id, {"driver_id": driver_id})
        self._log(tid, actor, "driver_assigned", "fleet_vehicles", vehicle_id, {"driver_id": driver_id, "from": day})

    def _end_assignments(self, tid: str, day: str, **where: str) -> None:
        for row in self._rows("fleet_assignments", tid, **where):
            if not row["to_date"]:
                self._update("fleet_assignments", tid, row["id"], {"to_date": max(day, row["from_date"])})

    # ── Papers ─────────────────────────────────────────────────────────────
    def list_documents(self, tid: str, cid: str, owner_id: Optional[str] = None, history: bool = False) -> List[Dict[str, Any]]:
        """Papers of vehicles in use and drivers who have not left, soonest expiry first."""
        owners = {v["id"]: v["reg_no"] for v in self._rows("fleet_vehicles", tid, company_id=cid) if v["status"] == "active" or owner_id}
        owners.update({d["id"]: d["name"] for d in self._rows("fleet_drivers", tid, company_id=cid) if d["status"] == "active" or owner_id})
        rows = [
            self._show_document(d, owners[d["owner_id"]]) for d in self._rows("fleet_documents", tid, company_id=cid)
            if d["owner_id"] in owners and owner_id in (None, d["owner_id"]) and (d["status"] == "current" or (history and d["status"] == "replaced"))
        ]
        return sorted(rows, key=lambda d: (d["status"] != "current", d["expires_on"] or "9999"))

    @staticmethod
    def _show_document(row: Dict[str, Any], owner_name: str) -> Dict[str, Any]:
        out = {k: v for k, v in row.items() if k != "file_key"}
        left = days_until(row["expires_on"]) if row["expires_on"] else None
        state = "replaced" if row["status"] == "replaced" else "ok" if left is None else "expired" if left < 0 else "due_soon" if left <= row["remind_days"] else "ok"
        return {**out, "label": PAPERS[row["owner_type"]][row["kind"]], "owner_name": owner_name, "days_left": left, "state": state, "has_file": bool(row["file_key"])}

    def add_document(self, tid: str, cid: str, owner_type: str, owner_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            document_id = self._add_document(tid, cid, owner_type, owner_id, data, actor)
        return next(d for d in self.list_documents(tid, cid, owner_id, history=True) if d["id"] == document_id)

    def _add_document(self, tid: str, cid: str, owner_type: str, owner_id: str, data: Dict[str, Any], actor: str) -> str:
        """Add a paper. It takes the place of an older one of the same kind, which stays in the history."""
        table, label = ("fleet_vehicles", "Vehicle") if owner_type == "vehicle" else ("fleet_drivers", "Driver")
        self._get(table, tid, cid, owner_id, label, lock=True)
        kind = choice(data.get("kind"), "Paper", tuple(PAPERS[owner_type]))
        issued = iso_date(data["issued_on"], "Valid from") if data.get("issued_on") else None
        expires = iso_date(data["expires_on"], "Valid until") if data.get("expires_on") else None
        if not expires and kind not in ("registration", "road_tax", "other"):
            raise ValueError("Please fill in: valid until")
        if issued and expires and expires < issued:
            raise ValueError("It cannot end before it starts")
        document_id = new_id("fdc")
        status = "current"
        if kind != "other":
            for old in self._rows("fleet_documents", tid, owner_id=owner_id, kind=kind, status="current"):
                if (expires or "9999") >= (old["expires_on"] or "9999"):
                    self._update("fleet_documents", tid, old["id"], {"status": "replaced"})
                else:
                    status = "replaced"  # an older paper typed in late
        file_key, file_name, file_type = self._store_file(tid, document_id, data.get("file"))
        expense_id = None
        if data.get("cost"):
            if owner_type != "vehicle":
                raise ValueError("Only the cost of a vehicle's papers can be recorded here")
            expense_id = self._spend(tid, cid, {
                "kind": "insurance" if kind == "insurance" else "permit_tax", "vehicle_id": owner_id, "amount": data["cost"], "gst_rate": data.get("gst_rate"),
                "paid_from": data.get("paid_from") or "bank", "vendor_id": data.get("vendor_id"), "spent_on": data.get("paid_on"),
                "bill_ref": data.get("number"), "note": PAPERS[owner_type][kind],
            }, actor)["id"]
        self._insert("fleet_documents", {
            "id": document_id, "tenant_id": tid, "company_id": cid, "owner_type": owner_type, "owner_id": owner_id, "kind": kind, "number": text(data.get("number"), 60),
            "issuer": text(data.get("issuer"), 100), "issued_on": issued, "expires_on": expires, "remind_days": whole(data["remind_days"], "Remind before", 365) if data.get("remind_days") else 30,
            "file_key": file_key, "file_name": file_name, "file_type": file_type, "expense_id": expense_id, "status": status, "created_by": actor, "created_at": utc_now_iso(),
        })
        self._log(tid, actor, "paper_added", "fleet_documents", document_id, {"kind": kind, "expires_on": expires})
        return document_id

    def _store_file(self, tid: str, document_id: str, upload: Any) -> Tuple[Optional[str], str, str]:
        if not upload:
            return None, "", ""
        if not isinstance(upload, dict):
            raise ValueError("The file could not be read")
        kind = choice(upload.get("type"), "File type", tuple(FILE_TYPES))
        try:
            data = base64.b64decode(str(upload.get("data") or ""), validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("The file could not be read") from None
        if len(data) > MAX_FILE:
            raise ValueError("The file is larger than 5 MB. Take a smaller photo or scan")
        if not data.startswith(FILE_TYPES[kind]):
            raise ValueError("The file must be a PDF, JPG or PNG")
        key = f"fleet/{document_id}"
        self.storage.put(tid, key, data, kind)
        return key, text(upload.get("name"), 120) or "paper", kind

    def document_file(self, tid: str, cid: str, document_id: str) -> Dict[str, Any]:
        row = self._get("fleet_documents", tid, cid, document_id, "Paper")
        if not row["file_key"]:
            raise KeyError("No file was added to this paper")
        try:
            data = self.storage.get(tid, row["file_key"])
        except OSError:
            raise KeyError("The file is missing from storage") from None
        return {"name": row["file_name"], "type": row["file_type"], "data": base64.b64encode(data).decode("ascii")}

    def remove_document(self, tid: str, cid: str, document_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("fleet_documents", tid, cid, document_id, "Paper", lock=True)
            self._update("fleet_documents", tid, document_id, {"status": "removed"})
            self._log(tid, actor, "paper_removed", "fleet_documents", document_id, {"kind": row["kind"], "expires_on": row["expires_on"]})
            if row["status"] == "current" and row["kind"] != "other":
                older = [d for d in self._rows("fleet_documents", tid, owner_id=row["owner_id"], kind=row["kind"], status="replaced")]
                if older:  # removing a mistake brings the earlier paper back
                    self._update("fleet_documents", tid, max(older, key=lambda d: d["expires_on"] or "9999")["id"], {"status": "current"})
        return {"status": "removed"}

    def road_blocks(self, tid: str, cid: str, vehicle_id: str, driver_id: str, day: str) -> List[str]:
        """Papers already expired on a day, which should keep this vehicle and driver off the road."""
        return [
            f"{d['owner_name']}: {d['label']} expired on {say_day(d['expires_on'])}"
            for d in [*self.list_documents(tid, cid, vehicle_id), *self.list_documents(tid, cid, driver_id)]
            if d["expires_on"] and d["expires_on"] < day and d["kind"] in NEEDED_ON_ROAD[d["owner_type"]]
        ]
