from __future__ import annotations

import datetime as dt
import json
from typing import Any, Dict, List, Optional

from packages.modules.fleet.common import (
    choice, days_until, new_id, number, past_date, plain, present, required, round_qty, say_day, text, to_decimal, today, utc_now_iso, whole,
)
from packages.modules.fleet.trips import TripsMixin

JOB_KINDS = {"service": "Service", "breakdown": "Breakdown", "accident": "Accident", "tyres": "Tyres", "other": "Other work"}
DUE_SOON_KM = 500
DUE_SOON_DAYS = 10


class MaintenanceMixin(TripsMixin):
    """Regular service by distance or time, and workshop jobs."""

    # ── Service plans ──────────────────────────────────────────────────────
    def list_plans(self, tid: str, cid: str, vehicle_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Active plans of vehicles in use, most urgent first."""
        vehicles = {v["id"]: v for v in self._rows("fleet_vehicles", tid, company_id=cid, status="active")}
        where = {"company_id": cid, "status": "active", **({"vehicle_id": vehicle_id} if vehicle_id else {})}
        order = {"overdue": 0, "due_soon": 1, "ok": 2}
        out = [self._show_plan(p, vehicles[p["vehicle_id"]]) for p in self._rows("fleet_service_plans", tid, "task", **where) if p["vehicle_id"] in vehicles]
        return sorted(out, key=lambda p: (order[p["state"]], p["reg_no"]))

    @staticmethod
    def _show_plan(plan: Dict[str, Any], vehicle: Dict[str, Any]) -> Dict[str, Any]:
        km_left = days_left = due_on = due_km = None
        if to_decimal(plan["every_km"]):
            due_km = to_decimal(plan["last_done_km"]) + to_decimal(plan["every_km"])
            km_left = due_km - to_decimal(vehicle["odometer"])
        if plan["every_days"]:
            due_on = (dt.date.fromisoformat(plan["last_done_on"]) + dt.timedelta(days=plan["every_days"])).isoformat()
            days_left = days_until(due_on)
        late = (km_left is not None and km_left < 0) or (days_left is not None and days_left < 0)
        soon = (km_left is not None and km_left <= DUE_SOON_KM) or (days_left is not None and days_left <= DUE_SOON_DAYS)
        return {
            **present(plan), "reg_no": vehicle["reg_no"], "due_on": due_on, "due_km": float(due_km) if due_km is not None else None,
            "km_left": float(km_left) if km_left is not None else None, "days_left": days_left, "state": "overdue" if late else "due_soon" if soon else "ok",
        }

    def add_plan(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, vehicle_id="vehicle", task="work")
        every_km, every_days = round_qty(number(data.get("every_km"), "Every km")), whole(data.get("every_days"), "Every days")
        if not every_km and not every_days:
            raise ValueError("Say how often: every so many km, days, or both")
        with self.db.transaction(tid):
            vehicle = self._get("fleet_vehicles", tid, cid, data["vehicle_id"], "Vehicle", lock=True)
            last_km = round_qty(number(data["last_done_km"], "Last done at")) if data.get("last_done_km") not in (None, "") else to_decimal(vehicle["odometer"])
            if last_km > to_decimal(vehicle["odometer"]):
                raise ValueError(f"{vehicle['reg_no']} has only run {plain(vehicle['odometer'])} km")
            plan_id = new_id("fsp")
            self._insert("fleet_service_plans", {
                "id": plan_id, "tenant_id": tid, "company_id": cid, "vehicle_id": vehicle["id"], "task": text(data["task"], 120), "every_km": every_km,
                "every_days": every_days, "last_done_on": past_date(data.get("last_done_on"), "Last done on"), "last_done_km": last_km, "created_at": utc_now_iso(),
            })
            self._log(tid, actor, "service_plan_added", "fleet_service_plans", plan_id, {"task": text(data["task"], 120)})
        return self._pick(self.list_plans(tid, cid), plan_id, "Service plan")

    def stop_plan(self, tid: str, cid: str, plan_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._get("fleet_service_plans", tid, cid, plan_id, "Service plan", lock=True)
            self._update("fleet_service_plans", tid, plan_id, {"status": "stopped"})
            self._log(tid, actor, "service_plan_stopped", "fleet_service_plans", plan_id)
        return {"status": "stopped"}

    # ── Workshop jobs ──────────────────────────────────────────────────────
    def list_jobs(self, tid: str, cid: str, vehicle_id: Optional[str] = None) -> List[Dict[str, Any]]:
        vehicles = {v["id"]: v["reg_no"] for v in self._rows("fleet_vehicles", tid, company_id=cid)}
        costs = {e["id"]: e for e in self._rows("fleet_expenses", tid, company_id=cid, status="posted")}
        where = {"company_id": cid, **({"vehicle_id": vehicle_id} if vehicle_id else {})}
        out = []
        for j in self._rows("fleet_jobs", tid, "opened_on DESC, job_no DESC", **where):
            end = dt.date.fromisoformat(j["closed_on"] or today())
            out.append({
                **present(j), "plan_ids": json.loads(j["plan_ids"]), "label": JOB_KINDS[j["kind"]], "reg_no": vehicles[j["vehicle_id"]],
                "cost": float(costs[j["expense_id"]]["amount"]) if j["expense_id"] in costs else 0.0,
                "days": (end - dt.date.fromisoformat(j["opened_on"])).days,
            })
        return sorted(out, key=lambda j: j["status"] != "open")

    def open_job(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            job_id = self._open_job(tid, cid, data, actor)
        return self._pick(self.list_jobs(tid, cid), job_id, "Job")

    def _open_job(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> str:
        required(data, vehicle_id="vehicle", kind="type of work", problem="what is wrong or due")
        vehicle = self._get("fleet_vehicles", tid, cid, data["vehicle_id"], "Vehicle", lock=True)
        if vehicle["status"] != "active":
            raise ValueError(f"{vehicle['reg_no']} is no longer in use")
        plan_ids = self._plan_ids(tid, cid, vehicle["id"], data.get("plan_ids"))
        job_id = new_id("fjb")
        self._insert("fleet_jobs", {
            "id": job_id, "tenant_id": tid, "company_id": cid, "job_no": self._next(tid, cid, "VJOB"), "vehicle_id": vehicle["id"], "trip_id": data.get("trip_id") or None,
            "kind": choice(data["kind"], "Type of work", tuple(JOB_KINDS)), "problem": text(data["problem"], 300), "plan_ids": plan_ids, "off_road": bool(data.get("off_road", True)),
            "opened_on": past_date(data.get("opened_on"), "Date"), "workshop": text(data.get("workshop"), 120), "created_by": actor, "created_at": utc_now_iso(),
        })
        self._log(tid, actor, "job_opened", "fleet_jobs", job_id, {"problem": text(data["problem"], 300)})
        return job_id

    def _plan_ids(self, tid: str, cid: str, vehicle_id: str, ids: Any) -> List[str]:
        plan_ids = [str(i) for i in (ids or [])]
        for plan_id in plan_ids:
            if self._get("fleet_service_plans", tid, cid, plan_id, "Service plan")["vehicle_id"] != vehicle_id:
                raise ValueError("That service belongs to another vehicle")
        return plan_ids

    def finish_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Close a job, restart the services it covered, and post its cost if there is one."""
        required(data, work_done="work done", odometer="odometer")
        day = past_date(data.get("closed_on"), "Finished on")
        expense = None
        with self.db.transaction(tid):
            job = self._open(tid, cid, job_id)
            if day < job["opened_on"]:
                raise ValueError(f"The job started on {say_day(job['opened_on'])}")
            vehicle = self._get("fleet_vehicles", tid, cid, job["vehicle_id"], "Vehicle", lock=True)
            odometer = self._record_reading(tid, vehicle, day, data["odometer"], ("service", job_id), bool(data.get("confirm_odometer")))
            plan_ids = self._plan_ids(tid, cid, vehicle["id"], data["plan_ids"] if "plan_ids" in data else json.loads(job["plan_ids"]))
            for plan_id in plan_ids:
                self._update("fleet_service_plans", tid, plan_id, {"last_done_on": day, "last_done_km": odometer})
            if data.get("cost") and number(data["cost"], "Cost"):
                expense = self._spend(tid, cid, {
                    "kind": "tyres" if job["kind"] == "tyres" else "repair", "vehicle_id": vehicle["id"], "amount": data["cost"], "gst_rate": data.get("gst_rate"),
                    "paid_from": data.get("paid_from") or "cash", "vendor_id": data.get("vendor_id"), "bill_ref": data.get("bill_ref"), "spent_on": day,
                    "trip_id": job["trip_id"], "note": f"{job['job_no']}: {text(data['work_done'], 200)}"}, actor)
            self._update("fleet_jobs", tid, job_id, {
                "status": "done", "closed_on": day, "odometer": odometer, "work_done": text(data["work_done"], 1000), "plan_ids": plan_ids,
                "workshop": text(data.get("workshop"), 120) or job["workshop"], "expense_id": expense["id"] if expense else None,
            })
            self._log(tid, actor, "job_finished", "fleet_jobs", job_id, {"cost": str(data.get("cost") or 0)})
        if expense:
            self._announce(tid, expense)
        return self._pick(self.list_jobs(tid, cid), job_id, "Job")

    def cancel_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._open(tid, cid, job_id)
            self._update("fleet_jobs", tid, job_id, {"status": "cancelled", "closed_on": today()})
            self._log(tid, actor, "job_cancelled", "fleet_jobs", job_id)
        return self._pick(self.list_jobs(tid, cid), job_id, "Job")

    def _open(self, tid: str, cid: str, job_id: str) -> Dict[str, Any]:
        job = self._get("fleet_jobs", tid, cid, job_id, "Job", lock=True)
        if job["status"] != "open":
            raise ValueError(f"{job['job_no']} is already closed")
        return job
