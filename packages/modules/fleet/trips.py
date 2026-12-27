from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.fleet.common import (
    ACC_FREIGHT_INCOME, ZERO, amount_of, choice, day_of, days_until, moment, new_id, number, past_date, past_moment, plain, present, required, round_money, say_time,
    text, to_decimal, today, utc_now_iso,
)
from packages.modules.fleet.money import GST_RATES, MoneyMixin

LOG_KINDS = ("passed", "halt", "delay", "breakdown")
OPEN = ("planned", "on_road")


class TripsMixin(MoneyMixin):
    """Planning, dispatch, the route as it happened, settlement and freight billing."""

    # ── Reading ────────────────────────────────────────────────────────────
    def list_trips(self, tid: str, cid: str, driver_id: Optional[str] = None, vehicle_id: Optional[str] = None) -> List[Dict[str, Any]]:
        where = {"company_id": cid, **({"driver_id": driver_id} if driver_id else {}), **({"vehicle_id": vehicle_id} if vehicle_id else {})}
        trips = self._rows("fleet_trips", tid, "planned_start DESC, trip_no DESC", **where)
        vehicles = {v["id"]: v for v in self._rows("fleet_vehicles", tid, company_id=cid)}
        drivers = {d["id"]: d for d in self._rows("fleet_drivers", tid, company_id=cid)}
        costs: Dict[str, Any] = {}
        for e in self._rows("fleet_expenses", tid, company_id=cid, status="posted"):
            if e["trip_id"]:
                costs[e["trip_id"]] = costs.get(e["trip_id"], ZERO) + to_decimal(e["amount"])
        stops: Dict[str, List[Dict[str, Any]]] = {}
        for s in self._rows("fleet_stops", tid, "seq"):
            stops.setdefault(s["trip_id"], []).append(s)
        last: Dict[str, Dict[str, Any]] = {}
        on_road = {t["id"] for t in trips if t["status"] == "on_road"}
        for trip_id in on_road:
            for entry in self._rows("fleet_route_log", tid, "happened_at, created_at", trip_id=trip_id):
                if entry["place"]:
                    last[trip_id] = entry
        fills: Dict[str, List[Dict[str, Any]]] = {}
        for f in self.list_fuel(tid, cid, vehicle_id):
            fills.setdefault(f["vehicle_id"], []).append(f)
        now = utc_now_iso()
        out = []
        for t in trips:
            cost, freight = costs.get(t["id"], ZERO), to_decimal(t["freight_amount"])
            km = to_decimal(t["end_odometer"]) - to_decimal(t["start_odometer"]) if t["end_odometer"] else ZERO
            mine = stops.get(t["id"], [])
            fuel, fuel_known = self._trip_fuel(t, km, fills.get(t["vehicle_id"], []))
            full = cost + fuel
            out.append({
                **present(t), "reg_no": vehicles[t["vehicle_id"]]["reg_no"], "model": vehicles[t["vehicle_id"]]["model"], "driver_name": drivers[t["driver_id"]]["name"],
                "driver_phone": drivers[t["driver_id"]]["phone"], "km": float(km), "cost": float(cost), "fuel_estimate": float(fuel), "fuel_known": fuel_known,
                "profit": float(freight - full) if freight and km else None, "cost_per_km": round(float(full / km), 2) if km else None, "stops_total": len(mine), "stops_done": sum(1 for s in mine if s["status"] == "done"),
                "late": (t["status"] == "on_road" and now > t["planned_end"]) or (t["status"] == "planned" and now > t["planned_start"]),
                "last_place": last.get(t["id"], {}).get("place", ""), "last_seen": last.get(t["id"], {}).get("happened_at"),
            })
        return out

    @staticmethod
    def _trip_fuel(trip: Dict[str, Any], km: Decimal, fills: List[Dict[str, Any]]) -> Tuple[Decimal, bool]:
        """Fuel a finished trip used, estimated from its distance when no fill was recorded on it. False when there is nothing to go by."""
        if any(f["trip_id"] == trip["id"] for f in fills):
            return ZERO, True
        if not km:
            return ZERO, False
        day = day_of(trip["ended_at"])
        normal = next((f["normal"] for f in fills if f["normal"]), None)
        rate = next((f["rate"] for f in fills if f["filled_on"] <= day), fills[-1]["rate"] if fills else None)
        if not normal or not rate:
            return ZERO, False
        return round_money(km / to_decimal(normal) * to_decimal(rate)), True

    def get_trip(self, tid: str, cid: str, trip_id: str) -> Dict[str, Any]:
        trip = self._pick(self.list_trips(tid, cid), trip_id, "Trip")
        challans = {c["id"]: c for c in self._rows("fleet_consignments", tid, company_id=cid)}
        balance = self.driver_balances(tid, cid, trip_id).get(trip["driver_id"], ZERO)
        given = [present(m) for m in self._rows("fleet_driver_money", tid, "happened_on, created_at", trip_id=trip_id)]
        return {
            **trip,
            "stops": [{**s, "challan_no": challans.get(s["consignment_id"], {}).get("challan_no", "")} for s in self._rows("fleet_stops", tid, "seq", trip_id=trip_id)],
            "log": self._rows("fleet_route_log", tid, "happened_at, created_at", trip_id=trip_id),
            "expenses": self.list_expenses(tid, cid, trip_id=trip_id),
            "driver_money": given,
            "driver_holds": float(balance),
            "blocks": self.road_blocks(tid, cid, trip["vehicle_id"], trip["driver_id"], today()) if trip["status"] == "planned" else [],
        }

    # ── Goods leaving from Sales ───────────────────────────────────────────
    def on_dispatched(self, event: Dict[str, Any]) -> None:
        """A delivery challan from Sales waits here for a vehicle, unless a courier was named."""
        delivery, invoice = event["payload"]["delivery"], event["payload"].get("invoice") or {}
        if text(delivery.get("carrier")).lower() not in ("", "own", "own vehicle", "self"):
            return
        tid = event["tenant_id"]
        with self.db.transaction(tid):
            if self._rows("fleet_consignments", tid, delivery_id=delivery["id"]):
                return
            self._insert("fleet_consignments", {
                "id": new_id("fcn"), "tenant_id": tid, "company_id": delivery["company_id"], "delivery_id": delivery["id"], "challan_no": delivery["challan_no"],
                "customer_name": invoice.get("customer_name", ""), "value": round_money(invoice.get("grand_total") or 0), "dispatched_on": delivery["dispatch_date"], "created_at": utc_now_iso(),
            })

    def list_consignments(self, tid: str, cid: str, status: str = "waiting") -> List[Dict[str, Any]]:
        return [present(c) for c in self._rows("fleet_consignments", tid, "dispatched_on, challan_no", company_id=cid, status=status)]

    def dismiss_consignment(self, tid: str, cid: str, consignment_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """The goods went another way, for example the customer collected them."""
        with self.db.transaction(tid):
            row = self._get("fleet_consignments", tid, cid, consignment_id, "Delivery", lock=True)
            if row["status"] != "waiting":
                raise ValueError(f"{row['challan_no']} is not waiting for a vehicle")
            self._update("fleet_consignments", tid, consignment_id, {"status": "not_ours"})
            self._log(tid, actor, "delivery_dismissed", "fleet_consignments", consignment_id, {"challan_no": row["challan_no"]})
        return {"status": "not_ours"}

    # ── Planning ───────────────────────────────────────────────────────────
    def create_trip(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            trip_id = new_id("trp")
            values = self._trip_values(tid, cid, data, trip_id)
            trip_no = self._next(tid, cid, "TRIP")
            self._insert("fleet_trips", {"id": trip_id, "tenant_id": tid, "company_id": cid, "trip_no": trip_no, **values, "created_by": actor, "created_at": utc_now_iso()})
            self._set_stops(tid, cid, trip_id, data.get("stops") or [])
            self._log(tid, actor, "trip_planned", "fleet_trips", trip_id, {"trip_no": trip_no})
        return self.get_trip(tid, cid, trip_id)

    def update_trip(self, tid: str, cid: str, trip_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Change a plan. Once the vehicle has left, only the papers, goods and freight can change."""
        with self.db.transaction(tid):
            trip = self._get("fleet_trips", tid, cid, trip_id, "Trip", lock=True)
            if trip["status"] == "cancelled":
                raise ValueError(f"{trip['trip_no']} was cancelled")
            if trip["status"] == "planned":
                values = self._trip_values(tid, cid, {**trip, **data}, trip_id)
                if values["driver_id"] != trip["driver_id"] and (self._rows("fleet_driver_money", tid, trip_id=trip_id) or self._rows("fleet_expenses", tid, trip_id=trip_id, status="posted")):
                    raise ValueError("Money was already given or spent for this trip, so the driver cannot change. Cancel it and plan a new one")
                if values["vehicle_id"] != trip["vehicle_id"] and self._rows("fleet_expenses", tid, trip_id=trip_id, status="posted"):
                    raise ValueError("Costs are already recorded for this trip, so the vehicle cannot change. Cancel it and plan a new one")
                if "stops" in data:
                    self._release_stops(tid, trip_id)
                    self._set_stops(tid, cid, trip_id, data["stops"] or [])
            else:
                values = self._paper_values(tid, cid, {**trip, **data})
            if trip["invoice_id"] and any(str(values[k] or "") != str(trip[k] or "") for k in ("customer_id",)):
                raise ValueError(f"The freight was billed on {trip['invoice_no']}, so the customer cannot change")
            if trip["invoice_id"] and values["freight_amount"] != to_decimal(trip["freight_amount"]):
                raise ValueError(f"The freight was billed on {trip['invoice_no']}, so the amount cannot change")
            self._update("fleet_trips", tid, trip_id, values)
            self._log(tid, actor, "trip_changed", "fleet_trips", trip_id, {k: str(v) for k, v in values.items() if str(v) != str(trip[k])})
        return self.get_trip(tid, cid, trip_id)

    def _paper_values(self, tid: str, cid: str, data: Dict[str, Any]) -> Dict[str, Any]:
        customer = self._pick(self._customers(tid, cid), data["customer_id"], "Customer") if data.get("customer_id") else {}
        return {
            "goods": text(data.get("goods"), 300), "customer_id": customer.get("id"), "customer_name": customer.get("name", ""),
            "freight_amount": round_money(number(data.get("freight_amount"), "Freight")), "lr_no": text(data.get("lr_no"), 40),
            "eway_bill_no": text(data.get("eway_bill_no"), 40), "eway_valid_until": moment(data["eway_valid_until"], "E-way bill valid until") if data.get("eway_valid_until") else None,
            "notes": text(data.get("notes")),
        }

    def _trip_values(self, tid: str, cid: str, data: Dict[str, Any], trip_id: str) -> Dict[str, Any]:
        required(data, vehicle_id="vehicle", origin="from", destination="to", planned_start="leaves at", planned_end="back or done by")
        vehicle = self._get("fleet_vehicles", tid, cid, data["vehicle_id"], "Vehicle", lock=True)
        if vehicle["status"] != "active":
            raise ValueError(f"{vehicle['reg_no']} is no longer in use")
        driver_id = data.get("driver_id") or vehicle["driver_id"]
        if not driver_id:
            raise ValueError(f"Choose a driver. {vehicle['reg_no']} has no usual driver")
        driver = self._get("fleet_drivers", tid, cid, driver_id, "Driver", lock=True)
        if driver["status"] != "active":
            raise ValueError(f"{driver['name']} has left")
        start, end = moment(data["planned_start"], "Leaves at"), moment(data["planned_end"], "Back or done by")
        if end <= start:
            raise ValueError("The trip must end after it starts")
        load, capacity = number(data.get("load_kg"), "Load"), to_decimal(vehicle["capacity_kg"])
        if capacity and load > capacity:
            raise ValueError(f"{plain(load)} kg is {plain(load - capacity)} kg over what {vehicle['reg_no']} can carry")
        for other in self._rows("fleet_trips", tid, "planned_start", company_id=cid):
            if other["id"] == trip_id or other["status"] not in OPEN or not (start < other["planned_end"] and end > other["planned_start"]):
                continue
            busy = vehicle["reg_no"] if other["vehicle_id"] == vehicle["id"] else driver["name"] if other["driver_id"] == driver_id else ""
            if busy:
                raise ValueError(f"{busy} is on {other['trip_no']} to {other['destination']} from {say_time(other['planned_start'])} to {say_time(other['planned_end'])}")
        return {
            "vehicle_id": vehicle["id"], "driver_id": driver_id, "helper_name": text(data.get("helper_name"), 100), "origin": text(data["origin"], 120),
            "destination": text(data["destination"], 120), "load_kg": load, "planned_start": start, "planned_end": end, "planned_km": number(data.get("planned_km"), "Distance"),
            **self._paper_values(tid, cid, data),
        }

    def _set_stops(self, tid: str, cid: str, trip_id: str, stops: List[Dict[str, Any]]) -> None:
        for seq, stop in enumerate(stops, 1):
            consignment = None
            if stop.get("consignment_id"):
                consignment = self._get("fleet_consignments", tid, cid, stop["consignment_id"], "Delivery", lock=True)
                if consignment["status"] != "waiting":
                    raise ValueError(f"{consignment['challan_no']} is already on a trip")
                self._update("fleet_consignments", tid, consignment["id"], {"status": "on_trip", "trip_id": trip_id})
            if not text(stop.get("place")):
                raise ValueError(f"Stop {seq} needs a place")
            self._insert("fleet_stops", {
                "id": new_id("stp"), "tenant_id": tid, "trip_id": trip_id, "seq": seq, "place": text(stop["place"], 120), "kind": choice(stop.get("kind") or "delivery", "Stop", ("delivery", "pickup", "other")),
                "party_name": text(stop.get("party_name"), 120) or (consignment["customer_name"] if consignment else ""), "consignment_id": consignment["id"] if consignment else None,
            })

    def _release_stops(self, tid: str, trip_id: str) -> None:
        for c in self._rows("fleet_consignments", tid, trip_id=trip_id, status="on_trip"):
            self._update("fleet_consignments", tid, c["id"], {"status": "waiting", "trip_id": None})
        self.db.execute("DELETE FROM fleet_stops WHERE tenant_id = ? AND trip_id = ?", (tid, trip_id))

    def cancel_trip(self, tid: str, cid: str, trip_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, reason="reason")
        with self.db.transaction(tid):
            trip = self._get("fleet_trips", tid, cid, trip_id, "Trip", lock=True)
            if trip["status"] != "planned":
                raise ValueError(f"{trip['trip_no']} has already left, so it cannot be cancelled. Finish it instead")
            for c in self._rows("fleet_consignments", tid, trip_id=trip_id, status="on_trip"):
                self._update("fleet_consignments", tid, c["id"], {"status": "waiting", "trip_id": None})
            self._update("fleet_trips", tid, trip_id, {"status": "cancelled", "cancel_reason": text(data["reason"], 300)})
            self._log(tid, actor, "trip_cancelled", "fleet_trips", trip_id, {"reason": text(data["reason"], 300)})
        return self.get_trip(tid, cid, trip_id)

    # ── On the road ────────────────────────────────────────────────────────
    def start_trip(self, tid: str, cid: str, trip_id: str, data: Dict[str, Any], actor: str, may_override: bool = False) -> Dict[str, Any]:
        """Send the vehicle out. An expired paper stops it, unless someone with approval rights gives a reason."""
        required(data, start_odometer="odometer")
        at = past_moment(data.get("at"), "Left at")
        with self.db.transaction(tid):
            trip = self._get("fleet_trips", tid, cid, trip_id, "Trip", lock=True)
            if trip["status"] != "planned":
                raise ValueError(f"{trip['trip_no']} is not waiting to leave")
            vehicle = self._get("fleet_vehicles", tid, cid, trip["vehicle_id"], "Vehicle", lock=True)
            driver = self._get("fleet_drivers", tid, cid, trip["driver_id"], "Driver", lock=True)
            if self._rows("fleet_trips", tid, vehicle_id=vehicle["id"], status="on_road"):
                raise ValueError(f"{vehicle['reg_no']} is still on another trip. Finish that one first")
            if self._rows("fleet_trips", tid, driver_id=driver["id"], status="on_road"):
                raise ValueError(f"{driver['name']} is still on another trip. Finish that one first")
            for job in self._rows("fleet_jobs", tid, vehicle_id=vehicle["id"], status="open"):
                if job["off_road"]:
                    raise ValueError(f"{vehicle['reg_no']} is in the workshop: {job['problem']}")
            blocks = self.road_blocks(tid, cid, vehicle["id"], driver["id"], day_of(at))
            reason = text(data.get("override_reason"), 300)
            if blocks and not (reason and may_override):
                raise ValueError(". ".join(blocks) + (". Give a reason to send it anyway" if may_override else ". Renew it, or ask your manager"))
            odometer = self._record_reading(tid, vehicle, day_of(at), data["start_odometer"], ("trip_start", trip_id), bool(data.get("confirm_odometer")))
            self._update("fleet_trips", tid, trip_id, {"status": "on_road", "started_at": at, "start_odometer": odometer, "override_note": f"{'. '.join(blocks)}. Reason: {reason}" if blocks else ""})
            self._write_log(tid, trip_id, at, "started", trip["origin"], odometer, "", actor)
            self._log(tid, actor, "trip_started", "fleet_trips", trip_id, {"override": reason if blocks else ""})
        return self.get_trip(tid, cid, trip_id)

    def _write_log(self, tid: str, trip_id: str, at: str, kind: str, place: str, odometer: Any, note: str, actor: str) -> None:
        self._insert("fleet_route_log", {
            "id": new_id("rlg"), "tenant_id": tid, "trip_id": trip_id, "happened_at": at, "kind": kind, "place": place, "odometer": odometer, "note": note,
            "actor_id": actor, "created_at": utc_now_iso(),
        })

    @staticmethod
    def _same_minute(at: str, earliest: str) -> str:
        """Forms send whole minutes, so an entry in the same minute as the one before it is not earlier."""
        return max(at, earliest) if at[:16] == earliest[:16] else at

    def _moving(self, tid: str, cid: str, trip_id: str) -> Dict[str, Any]:
        trip = self._get("fleet_trips", tid, cid, trip_id, "Trip", lock=True)
        if trip["status"] != "on_road":
            raise ValueError(f"{trip['trip_no']} is not on the road")
        return trip

    def log_route(self, tid: str, cid: str, trip_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, place="place")
        kind = choice(data.get("kind") or "passed", "What happened", LOG_KINDS)
        at = past_moment(data.get("at"), "Time")
        with self.db.transaction(tid):
            trip = self._moving(tid, cid, trip_id)
            at = self._same_minute(at, trip["started_at"])
            if at < trip["started_at"]:
                raise ValueError(f"The trip started at {say_time(trip['started_at'])}")
            self._write_log(tid, trip_id, at, kind, text(data["place"], 120), None, text(data.get("note"), 300), actor)
            if kind == "breakdown":
                self._open_job(tid, cid, {"vehicle_id": trip["vehicle_id"], "trip_id": trip_id, "kind": "breakdown", "opened_on": day_of(at),
                                          "problem": text(data.get("note"), 300) or f"Broke down at {text(data['place'], 120)}"}, actor)
        return self.get_trip(tid, cid, trip_id)

    def finish_stop(self, tid: str, cid: str, stop_id: str, data: Dict[str, Any], actor: str, driver_id: Optional[str] = None) -> Dict[str, Any]:
        """Mark a stop done, or failed with a reason. Goods that could not be delivered wait for another trip."""
        result = choice(data.get("result") or "done", "Result", ("done", "failed"))
        note = text(data.get("note"), 300)
        if result == "failed" and not note:
            raise ValueError("Write why it could not be done")
        at = past_moment(data.get("at"), "Time")
        with self.db.transaction(tid):
            stop = self.db.fetchone("SELECT * FROM fleet_stops WHERE tenant_id = ? AND id = ?", (tid, stop_id))
            if not stop:
                raise KeyError("Stop not found")
            if driver_id and self._get("fleet_trips", tid, cid, stop["trip_id"], "Trip")["driver_id"] != driver_id:
                raise KeyError("Stop not found")
            trip = self._moving(tid, cid, stop["trip_id"])
            stop = self._pick(self._rows("fleet_stops", tid, trip_id=trip["id"]), stop_id, "Stop")  # again, now that the trip is locked
            if stop["status"] != "pending":
                raise ValueError(f"{stop['place']} is already marked")
            at = self._same_minute(at, trip["started_at"])
            if at < trip["started_at"]:
                raise ValueError(f"The trip started at {say_time(trip['started_at'])}")
            self._update("fleet_stops", tid, stop_id, {"status": result, "done_at": at, "received_by": text(data.get("received_by"), 100), "note": note})
            if stop["consignment_id"]:
                self._update("fleet_consignments", tid, stop["consignment_id"], {"status": "delivered"} if result == "done" else {"status": "waiting", "trip_id": None})
            detail = f"Received by {text(data['received_by'], 100)}" if data.get("received_by") else ""
            self._write_log(tid, trip["id"], at, "stop_done" if result == "done" else "stop_failed", stop["place"], None, ". ".join(x for x in (stop["party_name"], detail, note) if x), actor)
        return self.get_trip(tid, cid, trip["id"])

    def finish_trip(self, tid: str, cid: str, trip_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, end_odometer="odometer")
        at = past_moment(data.get("at"), "Finished at")
        with self.db.transaction(tid):
            trip = self._moving(tid, cid, trip_id)
            waiting = [s["place"] for s in self._rows("fleet_stops", tid, "seq", trip_id=trip_id, status="pending")]
            if waiting:
                raise ValueError(f"First mark what happened at: {', '.join(waiting)}")
            latest = max((e["happened_at"] for e in self._rows("fleet_route_log", tid, trip_id=trip_id)), default=trip["started_at"])
            at = self._same_minute(at, latest)
            if at < latest:
                raise ValueError(f"The last entry of this trip is at {say_time(latest)}. It cannot finish before that")
            vehicle = self._get("fleet_vehicles", tid, cid, trip["vehicle_id"], "Vehicle", lock=True)
            if number(data["end_odometer"], "Odometer") < to_decimal(trip["start_odometer"]):
                raise ValueError(f"The trip started at {plain(trip['start_odometer'])} km. Check the odometer")
            odometer = self._record_reading(tid, vehicle, day_of(at), data["end_odometer"], ("trip_end", trip_id), bool(data.get("confirm_odometer")))
            self._update("fleet_trips", tid, trip_id, {"status": "completed", "ended_at": at, "end_odometer": odometer})
            self._write_log(tid, trip_id, at, "finished", text(data.get("place"), 120) or trip["destination"], odometer, "", actor)
            self._log(tid, actor, "trip_finished", "fleet_trips", trip_id, {"km": str(odometer - to_decimal(trip["start_odometer"]))})
        return self.get_trip(tid, cid, trip_id)

    # ── Money at the end ───────────────────────────────────────────────────
    def settle_trip(self, tid: str, cid: str, trip_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Close the driver's money for a trip. `amount` changes hands now; any rest stays in the driver's account."""
        with self.db.transaction(tid):
            trip = self._get("fleet_trips", tid, cid, trip_id, "Trip", lock=True)
            if trip["status"] != "completed":
                raise ValueError(f"{trip['trip_no']} is {'already settled' if trip['status'] == 'settled' else 'not finished yet'}")
            holds = self.driver_balances(tid, cid, trip_id).get(trip["driver_id"], ZERO)
            amount = amount_of(data["amount"]) if to_decimal(number(data.get("amount"), "Amount")) else ZERO
            if amount > abs(holds):
                raise ValueError(f"Only ₹{plain(abs(holds))} is open on this trip")
            if amount:
                self._move_driver_money(tid, cid, trip["driver_id"], {
                    "kind": "returned" if holds > 0 else "paid", "amount": amount, "via": data.get("via"), "trip_id": trip_id, "happened_on": data.get("happened_on"), "note": "Settled"}, actor)
            self._update("fleet_trips", tid, trip_id, {"status": "settled"})
            self._log(tid, actor, "trip_settled", "fleet_trips", trip_id, {"driver_held": str(holds), "amount": str(amount)})
        return self.get_trip(tid, cid, trip_id)

    def bill_freight(self, tid: str, cid: str, trip_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Send the customer's invoice for the freight to Accounts."""
        rate = choice(str(data.get("gst_rate") or "0"), "GST", GST_RATES)
        with self.db.transaction(tid):
            trip = self._get("fleet_trips", tid, cid, trip_id, "Trip", lock=True)
            if trip["invoice_id"]:
                raise ValueError(f"Already billed on {trip['invoice_no']}")
            if trip["status"] not in ("completed", "settled"):
                raise ValueError("Finish the trip before billing it")
            freight = to_decimal(trip["freight_amount"])
            if not trip["customer_id"] or freight <= 0:
                raise ValueError("Add the customer and the freight to the trip first")
            customer = self._pick(self._customers(tid, cid), trip["customer_id"], "Customer")
            company = self.tenancy.get_company(tid, cid) or {}
            vehicle = self._get("fleet_vehicles", tid, cid, trip["vehicle_id"], "Vehicle")
            description = f"Freight {trip['origin']} to {trip['destination']}, {vehicle['reg_no']}, {trip['trip_no']}" + (f", LR {trip['lr_no']}" if trip["lr_no"] else "")
            invoice = self.finance.create_ar_invoice(
                tid, cid, customer["id"], customer["name"],
                [{"description": description, "hsn_sac": "996791", "qty": 1, "unit_price": float(freight), "tax_rate": float(rate), "account_code": ACC_FREIGHT_INCOME}],
                issue_date=past_date(data.get("issue_date"), "Invoice date"), ref_type="fleet_trip", ref_id=trip_id, actor_id=actor, place_of_supply=customer.get("state_code") or None,
                company_state=company.get("state_code") or None, customer_gstin=customer.get("gstin") or "",
            )
            self._update("fleet_trips", tid, trip_id, {"invoice_id": invoice["id"], "invoice_no": invoice["invoice_no"]})
            self._log(tid, actor, "freight_billed", "fleet_trips", trip_id, {"invoice_no": invoice["invoice_no"], "amount": str(freight)})
        return self.get_trip(tid, cid, trip_id)

    # ── The driver's own page ──────────────────────────────────────────────
    def _me(self, tid: str, cid: str, user_id: str) -> Dict[str, Any]:
        found = self._rows("fleet_drivers", tid, company_id=cid, user_id=user_id, status="active")
        if not found:
            raise PermissionError("Your login is not linked to a driver yet. Ask your manager to choose it on your driver record")
        return found[0]

    def my_trips(self, tid: str, cid: str, user_id: str) -> Dict[str, Any]:
        me = self._me(tid, cid, user_id)
        trips = self.list_trips(tid, cid, driver_id=me["id"])
        shown = [t for t in trips if t["status"] in OPEN or (t["status"] in ("completed", "settled") and days_until(day_of(t["ended_at"])) >= -7)]
        private = ("freight_amount", "profit", "cost_per_km", "cost", "fuel_estimate", "invoice_id", "invoice_no")
        full = [{**{k: v for k, v in t.items() if k not in private}, "stops": self._rows("fleet_stops", tid, "seq", trip_id=t["id"])} for t in shown]
        vehicles = {v["id"]: float(v["odometer"]) for v in self._rows("fleet_vehicles", tid, company_id=cid)}
        for t in full:
            t["vehicle_odometer"] = vehicles[t["vehicle_id"]]
        return {"driver": {"id": me["id"], "name": me["name"]}, "holds": float(self.driver_balances(tid, cid).get(me["id"], ZERO)), "trips": full}

    def my_action(self, tid: str, cid: str, trip_id: str, action: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """What a driver may do, only on their own trips and only with the money they hold."""
        me = self._me(tid, cid, actor)
        if self._get("fleet_trips", tid, cid, trip_id, "Trip")["driver_id"] != me["id"]:
            raise KeyError("Trip not found")
        if action == "start":
            self.start_trip(tid, cid, trip_id, data, actor)
        elif action == "log":
            self.log_route(tid, cid, trip_id, data, actor)
        elif action == "finish":
            self.finish_trip(tid, cid, trip_id, data, actor)
        elif action in ("expense", "fuel"):
            keep = ("kind", "amount", "note", "quantity", "odometer", "station", "full_tank", "confirm_odometer")
            body = {**{k: data[k] for k in keep if k in data}, "trip_id": trip_id, "paid_from": "driver"}
            self.add_fuel(tid, cid, body, actor) if action == "fuel" else self.add_expense(tid, cid, body, actor)
        else:
            raise KeyError("Not found")
        return {"status": "ok"}

    def my_stop(self, tid: str, cid: str, stop_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        self.finish_stop(tid, cid, stop_id, data, actor, driver_id=self._me(tid, cid, actor)["id"])
        return {"status": "ok"}
