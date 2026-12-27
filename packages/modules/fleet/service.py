from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.modules.fleet.common import FLEET_ROLES, ZERO, day_of, days_until, iso_date, plain, say_day, say_time, to_decimal, today, utc_now_iso
from packages.modules.fleet.maintenance import DUE_SOON_DAYS, DUE_SOON_KM, MaintenanceMixin
from packages.modules.fleet.money import EXPENSE_KINDS
from packages.modules.fleet.registry import EXPECTED, PAPERS


class FleetService(MaintenanceMixin):
    """Fleet & Transport Management."""

    def setup(self, tid: str, cid: str) -> Dict[str, Any]:
        """Create the role drivers need for My trips. Safe to repeat."""
        with self.db.transaction(tid):
            existing = {r["name"] for r in self.auth.list_roles(tid)}
            created: List[str] = [name for name in FLEET_ROLES if name not in existing]
            for name in created:
                self.auth.create_role(tid, name, FLEET_ROLES[name], "Sees and updates only their own trips")
            return {"roles_created": created}

    def options(self, tid: str, cid: str) -> Dict[str, Any]:
        """Choices for the forms, without balances or prices."""
        return {
            "vehicles": [{k: v[k] for k in ("id", "reg_no", "model", "driver_id", "odometer", "capacity_kg", "fuel_unit", "state")} for v in self.list_vehicles(tid, cid) if v["status"] == "active"],
            "drivers": [{k: d[k] for k in ("id", "name", "phone")} for d in self.list_drivers(tid, cid) if d["status"] == "active"],
            "customers": [{"id": c["id"], "name": c["name"]} for c in self._customers(tid, cid)],
            "vendors": [{"id": v["id"], "name": v["name"]} for v in self._vendors(tid, cid)],
            "users": [{"id": u["id"], "name": u.get("full_name") or u.get("email", "")} for u in self.auth.list_users(tid)],
            "consignments": self.list_consignments(tid, cid),
            "expense_kinds": [[k, label, gst] for k, (label, _, gst) in EXPENSE_KINDS.items() if k != "fuel"],
            "papers": {owner: list(kinds.items()) for owner, kinds in PAPERS.items()},
        }

    # ── What needs attention ───────────────────────────────────────────────
    def alerts(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Everything worth acting on, most urgent first. `key` stays the same while the problem does."""
        out: List[Dict[str, Any]] = []

        def add(level: str, kind: str, title: str, detail: str, ref_type: str, ref_id: str, key: str) -> None:
            out.append({"level": level, "kind": kind, "title": title, "detail": detail, "ref_type": ref_type, "ref_id": ref_id, "key": key})

        documents = self.list_documents(tid, cid)
        for d in documents:
            if d["state"] == "expired":
                add("danger", "paper", f"{d['owner_name']}: {d['label']} expired", f"Ended on {say_day(d['expires_on'])}", d["owner_type"], d["owner_id"], f"paper:{d['id']}:expired")
            elif d["state"] == "due_soon":
                left = "today" if d["days_left"] == 0 else "tomorrow" if d["days_left"] == 1 else f"in {d['days_left']} days"
                add("warn", "paper", f"{d['owner_name']}: {d['label']} ends {left}", f"Valid until {say_day(d['expires_on'])}", d["owner_type"], d["owner_id"], f"paper:{d['id']}:due")
        held = {(d["owner_id"], d["kind"]) for d in documents}
        for owner_type, table, name in (("vehicle", "fleet_vehicles", "reg_no"), ("driver", "fleet_drivers", "name")):
            for row in self._rows(table, tid, name, company_id=cid, status="active"):
                missing = [PAPERS[owner_type][k] for k in EXPECTED[owner_type] if (row["id"], k) not in held]
                if missing:
                    add("info", "missing_paper", f"{row[name]}: {' and '.join(missing)} not recorded", "Add the end date to be reminded in time", owner_type, row["id"], f"missing:{row['id']}")

        now = utc_now_iso()
        soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8)).replace(microsecond=0).isoformat()
        for t in self.list_trips(tid, cid):
            where = f"{t['reg_no']} with {t['driver_name']}"
            if t["status"] == "on_road" and t["late"]:
                add("danger", "trip", f"{t['trip_no']} to {t['destination']} is late", f"{where}, expected by {say_time(t['planned_end'])}", "trip", t["id"], f"late:{t['id']}")
            if t["status"] == "planned" and t["late"]:
                add("warn", "trip", f"{t['trip_no']} to {t['destination']} has not left", f"{where}, planned for {say_time(t['planned_start'])}", "trip", t["id"], f"not_left:{t['id']}")
            if t["status"] == "on_road" and t["eway_valid_until"] and t["eway_valid_until"] < soon:
                over = t["eway_valid_until"] < now
                add("danger", "eway", f"E-way bill of {t['trip_no']} {'has ended' if over else 'ends soon'}", f"Valid until {say_time(t['eway_valid_until'])}. Extend it on the e-way bill portal", "trip", t["id"], f"eway:{t['id']}:{over}")
            if t["status"] == "completed":
                add("info", "settle", f"Settle {t['trip_no']} with {t['driver_name']}", f"Finished on {say_day(day_of(t['ended_at']))}", "trip", t["id"], f"settle:{t['id']}")
        for p in self.list_plans(tid, cid):
            if p["state"] != "ok":
                parts = []
                if p["km_left"] is not None and p["km_left"] <= DUE_SOON_KM:
                    parts.append(f"{plain(Decimal(str(abs(p['km_left']))))} km {'over' if p['km_left'] < 0 else 'left'}")
                if p["days_left"] is not None and p["days_left"] <= DUE_SOON_DAYS:
                    parts.append(f"{'was' if p['days_left'] < 0 else 'is'} due on {say_day(p['due_on'])}")
                add("danger" if p["state"] == "overdue" else "warn", "service", f"{p['reg_no']}: {p['task']} {'is overdue' if p['state'] == 'overdue' else 'is due soon'}", ", ".join(parts), "vehicle", p["vehicle_id"], f"service:{p['id']}:{p['last_done_on']}:{p['state']}")
        newest: Dict[str, Dict[str, Any]] = {}
        for f in self.list_fuel(tid, cid):
            if f["mileage"]:
                newest.setdefault(f["vehicle_id"], f)
        active = {v["id"] for v in self._rows("fleet_vehicles", tid, company_id=cid, status="active")}
        for f in newest.values():
            if f["low"] and f["vehicle_id"] in active and days_until(f["filled_on"]) >= -30:
                add("warn", "mileage", f"{f['reg_no']} gave only {f['mileage']} km per {f['unit']}", f"Normal is about {f['normal']}. Check for a leak, theft or a wrong entry", "vehicle", f["vehicle_id"], f"mileage:{f['id']}")
        order = {"danger": 0, "warn": 1, "info": 2}
        return sorted(out, key=lambda a: order[a["level"]])

    def send_reminders(self, tid: str, cid: str) -> Dict[str, Any]:
        """Hand each new urgent alert to the notification engine once. Without that module the event has no listener and nothing is sent."""
        due = [a for a in self.alerts(tid, cid) if a["level"] != "info"]
        with self.db.transaction(tid):
            self.db.lock_row("core_tenants", tid, tid)
            sent = {r["reminder_key"] for r in self._rows("fleet_reminders", tid)}
            fresh = [a for a in due if a["key"] not in sent]
            for a in fresh:
                self._insert("fleet_reminders", {"tenant_id": tid, "reminder_key": a["key"], "sent_at": utc_now_iso()})
        people = [u["id"] for u in self.auth.list_users(tid) if self.auth.has_permission(tid, u["id"], "fleet.write")] if fresh else []
        for a in fresh:
            for user_id in people:
                self.events.publish(events_schema.NOTIFICATION_DISPATCH, {
                    "company_id": cid, "channel": "in_app", "recipient": user_id, "subject": a["title"], "body": a["detail"],
                    "metadata": {"module": "fleet", "ref_type": f"fleet_{a['ref_type']}", "ref_id": a["ref_id"], "route": "#/module/fleet"},
                }, tenant_id=tid)
        return {"new_alerts": len(fresh)}

    def overview(self, tid: str, cid: str) -> Dict[str, Any]:
        month = self.report(tid, cid, today()[:8] + "01", today())
        trips = {t["id"]: t for t in self.list_trips(tid, cid)}
        vehicles = [v for v in self.list_vehicles(tid, cid) if v["status"] == "active"]
        return {
            "vehicles": [{**v, "trip": trips.get(v["trip_id"])} for v in vehicles],
            "alerts": self.alerts(tid, cid),
            "waiting": self.list_consignments(tid, cid),
            "planned": sorted((t for t in trips.values() if t["status"] == "planned"), key=lambda t: t["planned_start"]),
            "month": month["totals"],
        }

    # ── One record with its history ────────────────────────────────────────
    def vehicle_file(self, tid: str, cid: str, vehicle_id: str) -> Dict[str, Any]:
        vehicle = self._vehicle(tid, cid, vehicle_id)
        names = {d["id"]: d["name"] for d in self._rows("fleet_drivers", tid, company_id=cid)}
        year_ago = (dt.date.fromisoformat(today()) - dt.timedelta(days=364)).isoformat()
        return {
            **vehicle, "documents": self.list_documents(tid, cid, vehicle_id, history=True), "plans": self.list_plans(tid, cid, vehicle_id),
            "jobs": self.list_jobs(tid, cid, vehicle_id), "fuel": self.list_fuel(tid, cid, vehicle_id), "trips": self.list_trips(tid, cid, vehicle_id=vehicle_id)[:50],
            "drivers": [{**a, "name": names.get(a["driver_id"], "")} for a in self._rows("fleet_assignments", tid, "from_date DESC, created_at DESC", vehicle_id=vehicle_id)],
            "year": next((v for v in self.report(tid, cid, year_ago, today())["vehicles"] if v["id"] == vehicle_id), None),
        }

    def driver_file(self, tid: str, cid: str, driver_id: str) -> Dict[str, Any]:
        return {
            **self._driver(tid, cid, driver_id), "documents": self.list_documents(tid, cid, driver_id, history=True),
            "account": self.driver_account(tid, cid, driver_id), "trips": self.list_trips(tid, cid, driver_id=driver_id)[:50],
        }

    # ── Reports ────────────────────────────────────────────────────────────
    def report(self, tid: str, cid: str, date_from: Optional[str] = None, date_to: Optional[str] = None) -> Dict[str, Any]:
        """Cost, distance, mileage and earnings per vehicle and driver between two dates, both included."""
        start, end = iso_date(date_from or today()[:8] + "01", "From"), iso_date(date_to or today(), "To")
        if end < start:
            raise ValueError("The end date is before the start date")
        inside = lambda day: start <= day <= end  # noqa: E731
        expenses = [e for e in self._rows("fleet_expenses", tid, company_id=cid, status="posted") if inside(e["spent_on"])]
        trips = [t for t in self.list_trips(tid, cid) if t["ended_at"] and inside(day_of(t["ended_at"]))]
        fills = [f for f in self.list_fuel(tid, cid) if f["mileage"] and inside(f["filled_on"])]
        jobs = [j for j in self._rows("fleet_jobs", tid, company_id=cid) if j["off_road"] and j["status"] != "cancelled"]
        readings: Dict[str, List[Dict[str, Any]]] = {}
        for r in self._rows("fleet_readings", tid):
            readings.setdefault(r["vehicle_id"], []).append(r)

        vehicles = []
        for v in self._rows("fleet_vehicles", tid, "reg_no", company_id=cid):
            costs: Dict[str, Decimal] = {}
            for e in expenses:
                if e["vehicle_id"] == v["id"]:
                    costs[e["kind"]] = costs.get(e["kind"], ZERO) + to_decimal(e["amount"])
            mine = [t for t in trips if t["vehicle_id"] == v["id"]]
            km, total, freight = self._distance(readings.get(v["id"], []), start, end), sum(costs.values(), ZERO), sum((Decimal(str(t["freight_amount"])) for t in mine), ZERO)
            used = [(Decimal(str(f["km"])), Decimal(str(f["used"]))) for f in fills if f["vehicle_id"] == v["id"]]
            if v["status"] != "active" and not (km or total or mine):
                continue
            off_road = sum(self._overlap(j["opened_on"], j["closed_on"] or today(), start, end) for j in jobs if j["vehicle_id"] == v["id"])
            vehicles.append({
                "id": v["id"], "reg_no": v["reg_no"], "model": v["model"], "trips": len(mine), "km": float(km), "fuel": float(costs.get("fuel", ZERO)),
                "tolls": float(costs.get("toll", ZERO) + costs.get("parking", ZERO)), "repairs": float(costs.get("repair", ZERO) + costs.get("tyres", ZERO)),
                "papers": float(costs.get("insurance", ZERO) + costs.get("permit_tax", ZERO)),
                "other": float(sum((costs.get(k, ZERO) for k in ("driver_allowance", "loading", "fine", "other")), ZERO)), "total": float(total),
                "freight": float(freight), "left_over": float(freight - total), "cost_per_km": round(float(total / km), 2) if km else None,
                "mileage": round(float(self._average(used)), 2) if used else None, "days_off_road": off_road,
            })
        drivers = []
        for d in self._rows("fleet_drivers", tid, "name", company_id=cid):
            mine = [t for t in trips if t["driver_id"] == d["id"]]
            if mine:
                on_time = sum(1 for t in mine if t["ended_at"] <= t["planned_end"])
                drivers.append({"id": d["id"], "name": d["name"], "trips": len(mine), "km": sum(t["km"] for t in mine), "on_time_pct": round(100 * on_time / len(mine)),
                                "failed_stops": sum(1 for t in mine for s in self._rows("fleet_stops", tid, trip_id=t["id"]) if s["status"] == "failed")})
        by_kind: Dict[str, Decimal] = {}
        for e in expenses:
            by_kind[e["kind"]] = by_kind.get(e["kind"], ZERO) + to_decimal(e["amount"])
        total, km, freight = sum(by_kind.values(), ZERO), sum((Decimal(str(v["km"])) for v in vehicles), ZERO), sum((Decimal(str(v["freight"])) for v in vehicles), ZERO)
        return {
            "from": start, "to": end, "vehicles": vehicles, "drivers": drivers,
            "by_kind": [{"kind": k, "label": EXPENSE_KINDS[k][0], "amount": float(a)} for k, a in sorted(by_kind.items(), key=lambda x: -x[1])],
            "totals": {"cost": float(total), "km": float(km), "freight": float(freight), "trips": len(trips), "cost_per_km": round(float(total / km), 2) if km else None},
            "months": self._months(tid, cid, end),
        }

    def _months(self, tid: str, cid: str, end: str) -> List[Dict[str, Any]]:
        """Total cost of the six months up to the end date."""
        year, month = int(end[:4]), int(end[5:7])
        keys = [f"{(year * 12 + month - 1 - n) // 12:04d}-{(year * 12 + month - 1 - n) % 12 + 1:02d}" for n in range(5, -1, -1)]
        sums = {k: ZERO for k in keys}
        for e in self._rows("fleet_expenses", tid, company_id=cid, status="posted"):
            if e["spent_on"][:7] in sums and e["spent_on"] <= end:
                sums[e["spent_on"][:7]] += to_decimal(e["amount"])
        return [{"month": k, "amount": float(v)} for k, v in sums.items()]

    @staticmethod
    def _distance(readings: List[Dict[str, Any]], start: str, end: str) -> Decimal:
        """Kilometres run between two dates, measured apart on each side of an odometer correction."""
        total = ZERO
        for segment in {r["segment"] for r in readings}:
            rows = [(r["day"], to_decimal(r["odometer"])) for r in readings if r["segment"] == segment and r["day"] <= end]
            inside = [o for d, o in rows if d >= start]
            if inside:
                before = [o for d, o in rows if d < start]
                total += max(inside) - (max(before) if before else min(inside))
        return total

    @staticmethod
    def _overlap(a: str, b: str, start: str, end: str) -> int:
        first, last = max(a, start), min(b, end)
        return (dt.date.fromisoformat(last) - dt.date.fromisoformat(first)).days + 1 if first <= last else 0
