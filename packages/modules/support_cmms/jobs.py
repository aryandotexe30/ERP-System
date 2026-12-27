from __future__ import annotations

import base64
import binascii
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.contracts import events_schema
from packages.modules.support_cmms.assets import OPEN_JOBS
from packages.modules.support_cmms.common import (
    ACC_CUSTOMER_PARTS, ACC_INVENTORY, ACC_PLANT_PARTS, ACC_SALES, ACC_SERVICE, PRIORITIES, ZERO, choice, iso_date, iso_time, moment, new_id, number,
    present, required, round_money, round_qty, text, to_decimal, whole, worktime,
)
from packages.modules.support_cmms.contracts import ContractsMixin

JOB_KINDS = ("breakdown", "preventive", "predictive", "installation", "inspection")
FREE_LABOUR = ("warranty", "comprehensive", "labour_only", "internal")
FREE_PARTS = ("warranty", "comprehensive", "internal")
IMAGE_STARTS = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
MAX_PHOTOS = 12


def read_image(value: Any, label: str, max_bytes: int) -> Tuple[str, bytes]:
    """Open a data: address from the browser. The bytes decide what it is, not the label it came with."""
    try:
        data = base64.b64decode(text(value).split(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"The {label} could not be read") from None
    if len(data) > max_bytes:
        raise ValueError(f"The {label} is too large")
    kind = next((k for k, start in IMAGE_STARTS.items() if data.startswith(start)), None)
    if not kind:
        raise ValueError(f"The {label} must be a PNG or JPEG picture")
    return kind, data


class JobsMixin(ContractsMixin):
    """Work orders for breakdowns and maintenance, from dispatch to the customer's signature and the bill."""

    # ── Reading ────────────────────────────────────────────────────────────
    def _job_rows(self, tid: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        names = self._names(tid, (r["assigned_to"] for r in rows))
        assets = {a: self._get("cmms_assets", tid, a, "Equipment") for a in {r["asset_id"] for r in rows if r["asset_id"]}}
        today = self.today()
        return [{
            **present(r), "assigned_name": names[r["assigned_to"]], "asset_no": assets[r["asset_id"]]["asset_no"] if r["asset_id"] else "", "asset_name": assets[r["asset_id"]]["name"] if r["asset_id"] else "",
            "serial_no": assets[r["asset_id"]]["serial_no"] if r["asset_id"] else "", "is_stopped": bool(r["down_from"] and not r["down_to"]),
            "overdue": r["status"] in OPEN_JOBS and bool((r["scheduled_on"] or r["due_on"] or today) < today),
        } for r in rows]

    def list_jobs(self, tid: str, cid: str, scope: str = "open", user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """scope: open, done or all. user_id limits it to one technician's jobs."""
        rows = self._rows("cmms_jobs", tid, "created_at DESC, job_no DESC", company_id=cid, **({"assigned_to": user_id} if user_id else {}))
        if scope != "all":
            rows = [r for r in rows if (r["status"] in OPEN_JOBS) == (scope == "open")]
        if scope == "open":
            rows.sort(key=lambda r: (r["scheduled_on"] or r["due_on"] or "", r["scheduled_time"] or "24", -PRIORITIES.index(r["priority"])))
        return self._job_rows(tid, rows)

    def get_job(self, tid: str, cid: str, job_id: str) -> Dict[str, Any]:
        row = self._get("cmms_jobs", tid, job_id, "Job", cid)
        parts = [present(p) for p in self._rows("cmms_job_parts", tid, "issued_at, id", job_id=job_id)]
        for p in parts:
            item = self.inventory.get_item(tid, p["item_id"]) or {}
            p.update(sku=item.get("sku", ""), item_name=item.get("name", ""), uom=item.get("uom", ""), tax_rate=float(item.get("tax_rate", 18)), qty_used=round(p["qty"] - p["qty_returned"], 4))
        visits = self._rows("cmms_job_visits", tid, "travel_at, check_in_at", job_id=job_id)
        names = self._names(tid, [v["user_id"] for v in visits] + [row["completed_by"], row["created_by"]])
        ticket = self._get("cmms_tickets", tid, row["ticket_id"], "Ticket") if row["ticket_id"] else None
        points = [self._point_view(tid, p) for p in self._rows("cmms_points", tid, "name", asset_id=row["asset_id"])] if row["asset_id"] else []
        contract = self._get("cmms_contracts", tid, row["contract_id"], "Contract") if row["contract_id"] else None
        job = {
            **self._job_rows(tid, [row])[0], "parts": parts, "visits": [{**v, "user_name": names[v["user_id"]]} for v in visits], "points": points,
            "photos": self._rows("cmms_job_photos", tid, "created_at", job_id=job_id), "completed_by_name": names[row["completed_by"]], "created_by_name": names[row["created_by"]],
            "ticket_no": ticket["ticket_no"] if ticket else "", "ticket_status": ticket["status"] if ticket else "", "contract_no": contract["contract_no"] if contract else "",
        }
        return {**job, "charges": self._charges(tid, cid, job)}

    def _charges(self, tid: str, cid: str, job: Dict[str, Any]) -> Dict[str, Any]:
        """What the customer owes for this job under its cover, before GST."""
        settings = self.settings(tid, cid)
        billable = bool(job["customer_id"]) and job["cover"] != "internal"
        labour = billable and job["cover"] not in FREE_LABOUR
        return {
            "labour": round(job["labour_minutes"] / 60 * settings["labour_charge_rate"], 2) if labour else 0.0,
            "visit": settings["visit_charge"] if labour else 0.0,
            "parts": round(sum(p["qty_used"] * p["unit_price"] for p in job["parts"] if p["chargeable"]), 2) if billable else 0.0,
        }

    # ── Opening and dispatch ───────────────────────────────────────────────
    def create_job(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            job_id = self._open_job(tid, cid, data, actor)
        return self.get_job(tid, cid, job_id)

    def _open_job(self, tid: str, cid: str, data: Dict[str, Any], actor: str, extra: Optional[Dict[str, Any]] = None) -> str:
        ticket = self._get("cmms_tickets", tid, data["ticket_id"], "Ticket", cid) if text(data.get("ticket_id")) else None
        asset_id = text(data.get("asset_id")) or (ticket or {}).get("asset_id")
        asset = self._get("cmms_assets", tid, asset_id, "Equipment", cid) if asset_id else None
        if asset and asset["status"] == "retired":
            raise ValueError(f"{asset['asset_no']} is retired")
        if ticket and ticket["status"] == "closed":
            raise ValueError(f"{ticket['ticket_no']} is closed. Reopen it first")
        source = ticket or asset or {}
        customer_id = text(data.get("customer_id")) or (asset or {}).get("customer_id") or source.get("customer_id")
        customer = self._customer(tid, cid, customer_id) if customer_id else None
        if ticket and asset and ticket["customer_id"] and asset["customer_id"] and ticket["customer_id"] != asset["customer_id"]:
            raise ValueError(f"{asset['asset_no']} belongs to {asset['customer_name']}, not to the customer on the ticket")
        customer_name = customer["name"] if customer else text(data.get("customer_name")) or (asset or {}).get("customer_name") or source.get("customer_name", "")
        if not asset and not customer_name:
            raise ValueError("Choose the equipment, or the customer the job is for")
        title = text(data.get("title")) or (ticket or {}).get("subject", "")
        if not title:
            raise ValueError("Say what has to be done")
        cover = self._cover(asset, self._contracts_by_asset(tid, cid).get(asset["id"])) if asset else {"kind": "none", "contract_id": None}
        kind = choice(data.get("kind") or "breakdown", "Kind of job", JOB_KINDS)
        job_id, number_ = new_id("job"), self.numbering.next_number(tid, cid, "JOB")
        contact = {k: text(data.get(k)) or text((ticket or {}).get(k)) or text((asset or {}).get(k)) for k in ("contact_name", "contact_phone")}
        self._insert("cmms_jobs", {
            "id": job_id, "tenant_id": tid, "company_id": cid, "job_no": number_, "kind": kind, "title": title,
            "description": text(data.get("description")) or (ticket or {}).get("description", ""), "asset_id": asset_id or None, "ticket_id": ticket["id"] if ticket else None,
            "customer_id": customer["id"] if customer else None, "customer_name": customer_name, "contact_name": contact["contact_name"],
            "contact_phone": contact["contact_phone"] or (customer["phone"] if customer else ""), "site_address": text(data.get("site_address")) or (asset or {}).get("site_address", ""),
            "cover": cover["kind"], "contract_id": cover["contract_id"], "priority": choice(data.get("priority") or (ticket or {}).get("priority") or "normal", "Priority", PRIORITIES),
            "due_on": iso_date(data["due_on"], "Due on") if text(data.get("due_on")) else None, "est_minutes": whole(data.get("est_minutes") or 60, "Time needed", 5, 10080),
            "created_by": actor, "created_at": self.now(), **(extra or {}),
        })
        if data.get("is_stopped") and asset:
            self._stop_asset(tid, cid, job_id, asset, title, moment(data["down_from"], "Stopped since") if text(data.get("down_from")) else self.now(), actor)
        if ticket:
            self._ticket_event(tid, ticket["id"], actor, f"{number_} opened: {title}")
            if ticket["status"] in ("open", "waiting", "resolved"):
                self._set_ticket_status(tid, cid, ticket["id"], "in_progress")
        if text(data.get("assigned_to")) or text(data.get("scheduled_on")):
            self._assign(tid, cid, self._get("cmms_jobs", tid, job_id, "Job"), data, actor)
        self._log(tid, actor, "job_opened", "cmms_job", job_id, {"job_no": number_, "kind": kind, "title": title})
        return job_id

    def _stop_asset(self, tid: str, cid: str, job_id: str, asset: Dict[str, Any], reason: str, since: str, actor: str) -> None:
        """The machine cannot be used. Tell the shop floor too when it is one of theirs."""
        downtime_id = None
        manufacturing = self.services.get("manufacturing")
        if manufacturing and asset["mfg_machine_id"]:
            machine = next((m for m in manufacturing.kiosk_options(tid, cid)["machines"] if m["id"] == asset["mfg_machine_id"]), None)
            if machine and machine["status"] not in ("down", "retired"):
                downtime_id = manufacturing.start_downtime(tid, cid, {"work_center_id": machine["work_center_id"], "machine_id": machine["id"], "reason": reason}, actor)["id"]
        self._update("cmms_assets", tid, asset["id"], {"status": "down"})
        self._update("cmms_jobs", tid, job_id, {"down_from": since, "mfg_downtime_id": downtime_id})

    def _restart_asset(self, tid: str, cid: str, job: Dict[str, Any], at: str, actor: str) -> Dict[str, Any]:
        """The machine runs again, unless another open job still has it stopped."""
        if not job["down_from"] or job["down_to"]:
            return {}
        if at < job["down_from"]:
            raise ValueError("It cannot be running again before it stopped")
        others = [j for j in self._rows("cmms_jobs", tid, asset_id=job["asset_id"]) if j["id"] != job["id"] and j["status"] in OPEN_JOBS and j["down_from"] and not j["down_to"]]
        if others:
            if job["mfg_downtime_id"]:  # the stoppage on the shop floor goes on, under the other job
                self._update("cmms_jobs", tid, others[0]["id"], {"mfg_downtime_id": job["mfg_downtime_id"]})
        else:
            self._update("cmms_assets", tid, job["asset_id"], {"status": "in_service"})
            manufacturing = self.services.get("manufacturing")
            stops = manufacturing.list_downtime(tid, cid) if manufacturing and job["mfg_downtime_id"] else []
            if any(d["id"] == job["mfg_downtime_id"] and not d["ended_at"] for d in stops):  # the shop floor may have ended it already
                manufacturing.end_downtime(tid, cid, job["mfg_downtime_id"], actor)
        return {"down_to": at, "downtime_minutes": worktime.clock_minutes(job["down_from"], at)}

    def assign_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._assign(tid, cid, self._get("cmms_jobs", tid, job_id, "Job", cid, lock=True), data, actor)
        return self.get_job(tid, cid, job_id)

    def _assign(self, tid: str, cid: str, job: Dict[str, Any], data: Dict[str, Any], actor: str) -> None:
        if job["status"] not in ("open", "assigned", "on_hold"):
            raise ValueError(f"{job['job_no']} is {job['status'].replace('_', ' ')} and cannot be planned again")
        person = self._staff(tid, data.get("assigned_to"), "cmms.work")
        day = iso_date(data["scheduled_on"], "Visit on") if text(data.get("scheduled_on")) else None
        if day and day < self.today():
            raise ValueError("Choose today or a later day for the visit")
        values = {
            "assigned_to": person, "scheduled_on": day, "scheduled_time": iso_time(data["scheduled_time"], "Visit at") if text(data.get("scheduled_time")) else "",
            "status": "assigned" if person else "open", "hold_reason": "",
        }
        if text(data.get("priority")):
            values["priority"] = choice(data["priority"], "Priority", PRIORITIES)
        self._update("cmms_jobs", tid, job["id"], values)
        name = self._user_name(tid, person)
        self._log(tid, actor, "job_planned", "cmms_job", job["id"], {"assigned_to": name, "scheduled_on": day})
        if job["ticket_id"] and person:
            self._ticket_event(tid, job["ticket_id"], actor, f"{job['job_no']} given to {name}{f' for {worktime.spoken(day)}' if day else ''}")

    def cancel_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, reason="Reason")
        with self.db.transaction(tid):
            job = self._get("cmms_jobs", tid, job_id, "Job", cid, lock=True)
            if job["status"] not in OPEN_JOBS:
                raise ValueError(f"{job['job_no']} is already {job['status']}")
            if any(to_decimal(p["qty"]) > to_decimal(p["qty_returned"]) for p in self._rows("cmms_job_parts", tid, job_id=job_id)):
                raise ValueError("Return the spare parts to the store first")
            self._close_visit(tid, job_id)
            self._update("cmms_jobs", tid, job_id, {"status": "cancelled", "hold_reason": text(data["reason"]), "closed_at": self.now(), **self._restart_asset(tid, cid, job, self.now(), actor)})
            self._after_job(tid, job, done=False)
            if job["ticket_id"]:
                self._ticket_event(tid, job["ticket_id"], actor, f"{job['job_no']} cancelled: {text(data['reason'])}")
            self._log(tid, actor, "job_cancelled", "cmms_job", job_id, {"reason": text(data["reason"])})
        return self.get_job(tid, cid, job_id)

    # ── In the field ───────────────────────────────────────────────────────
    def _my_job(self, tid: str, cid: str, job_id: str, actor: str) -> Dict[str, Any]:
        """A job this person may work on: their own, one nobody has yet, or any for a manager."""
        job = self._get("cmms_jobs", tid, job_id, "Job", cid, lock=True)
        if job["assigned_to"] not in (None, actor) and not self._may(tid, actor, "cmms.write"):
            raise PermissionError(f"{job['job_no']} is given to {self._user_name(tid, job['assigned_to'])}")
        if job["status"] not in OPEN_JOBS:
            raise ValueError(f"{job['job_no']} is already {job['status']}")
        return job

    def _open_visit(self, tid: str, job_id: str) -> Optional[Dict[str, Any]]:
        return next((v for v in self._rows("cmms_job_visits", tid, job_id=job_id) if not v["check_out_at"]), None)

    def _close_visit(self, tid: str, job_id: str) -> None:
        visit = self._open_visit(tid, job_id)
        if visit:
            now = self.now()
            minutes = worktime.clock_minutes(visit["check_in_at"], now) if visit["check_in_at"] else 0
            self._update("cmms_job_visits", tid, visit["id"], {"check_out_at": now, "minutes": minutes})

    def start_travel(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            job = self._my_job(tid, cid, job_id, actor)
            if job["status"] in ("travelling", "working"):
                raise ValueError(f"{job['job_no']} is already {job['status']}")
            person = job["assigned_to"] or actor
            self._insert("cmms_job_visits", {"id": new_id("cjv"), "tenant_id": tid, "job_id": job_id, "user_id": person, "travel_at": self.now()})
            self._update("cmms_jobs", tid, job_id, {"status": "travelling", "assigned_to": person, "hold_reason": ""})
            self._log(tid, actor, "travel_started", "cmms_job", job_id)
        return self.get_job(tid, cid, job_id)

    def check_in(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Work starts. The phone's position is kept when it was shared."""
        place = ""
        if text(data.get("latitude")) and text(data.get("longitude")):
            lat, lng = number(data["latitude"], "Latitude", Decimal(-90)), number(data["longitude"], "Longitude", Decimal(-180))
            if lat > 90 or lng > 180:
                raise ValueError("That position is not on the map")
            place = f"{lat:.5f},{lng:.5f}"
        with self.db.transaction(tid):
            job = self._my_job(tid, cid, job_id, actor)
            if job["status"] == "working":
                raise ValueError(f"Work on {job['job_no']} has already started")
            person, visit = job["assigned_to"] or actor, self._open_visit(tid, job_id)
            if visit:
                self._update("cmms_job_visits", tid, visit["id"], {"check_in_at": self.now(), "check_in_place": place})
            else:
                self._insert("cmms_job_visits", {"id": new_id("cjv"), "tenant_id": tid, "job_id": job_id, "user_id": person, "check_in_at": self.now(), "check_in_place": place})
            self._update("cmms_jobs", tid, job_id, {"status": "working", "assigned_to": person, "hold_reason": ""})
            self._log(tid, actor, "checked_in", "cmms_job", job_id, {"place": place})
            if job["ticket_id"]:
                self._ticket_event(tid, job["ticket_id"], actor, f"Work started on {job['job_no']}")
        return self.get_job(tid, cid, job_id)

    def hold_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Stop for now, for example until a part arrives. The time so far is kept."""
        required(data, reason="Reason")
        with self.db.transaction(tid):
            job = self._my_job(tid, cid, job_id, actor)
            if job["status"] == "on_hold":
                raise ValueError(f"{job['job_no']} is already on hold")
            self._close_visit(tid, job_id)
            self._update("cmms_jobs", tid, job_id, {"status": "on_hold", "hold_reason": text(data["reason"])})
            if job["ticket_id"]:
                self._ticket_event(tid, job["ticket_id"], actor, f"{job['job_no']} on hold: {text(data['reason'])}")
            self._log(tid, actor, "job_held", "cmms_job", job_id, {"reason": text(data["reason"])})
        return self.get_job(tid, cid, job_id)

    def save_checklist(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            job = self._my_job(tid, cid, job_id, actor)
            self._update("cmms_jobs", tid, job_id, {"checklist": self._answers(job, data.get("checklist"))})
        return self.get_job(tid, cid, job_id)

    @staticmethod
    def _answers(job: Dict[str, Any], given: Any) -> List[Dict[str, str]]:
        """The job's own checks, with the results that were sent, in order."""
        checks = json.loads(job["checklist"])
        given = given or []
        if len(given) > len(checks):
            raise ValueError("The checklist has changed. Open the job again")
        for check, answer in zip(checks, given):
            check["result"] = choice(answer.get("result") or "", "Result", ("", "ok", "not_ok", "na"))
            check["note"] = text(answer.get("note"))
        return checks

    def add_job_reading(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            job = self._my_job(tid, cid, job_id, actor)
            point = self._get("cmms_points", tid, data.get("point_id"), "Reading", cid, lock=True)
            if point["asset_id"] != job["asset_id"]:
                raise ValueError("That reading belongs to other equipment")
            self._save_reading(tid, point, data, actor, job_id)
            self._act_on_point(tid, cid, point["id"])
        return self.get_job(tid, cid, job_id)

    # ── Spare parts ────────────────────────────────────────────────────────
    def issue_part(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Take a spare part from the store for this job, and book its cost."""
        required(data, item_id="Spare part", qty="Quantity")
        qty = round_qty(number(data["qty"], "Quantity", exclusive=True))
        if qty <= 0:
            raise ValueError("Quantity is too small")
        with self.db.transaction(tid):
            job = self._my_job(tid, cid, job_id, actor)
            item = self._item(tid, cid, data["item_id"])
            store = self._store_of(tid, cid, text(data.get("warehouse_id")))
            serial = text(data.get("serial_no")) or None
            if item["track_serial"] and (not serial or qty != 1):
                raise ValueError(f"{item['name']} is tracked by serial number. Add one unit at a time, with its serial number")
            batch = text(data.get("batch_no")) or (self._pick_batch(tid, cid, item["id"], store["id"], qty) if item["track_batch"] else None)
            entry = self.inventory.record_stock_movement(
                tid, cid, item["id"], store["id"], -float(qty), movement_type="issue", batch_no=batch, serial_no=serial, ref_type="cmms_job", ref_id=job_id, actor_id=actor)
            cost = abs(to_decimal(entry["total_value"]))
            account = self._account(tid, cid, ACC_CUSTOMER_PARTS if job["cover"] != "internal" else ACC_PLANT_PARTS)
            self._post_parts(tid, cid, account, cost, f"{item['name']} used on {job['job_no']}", job_id, actor)
            charge = bool(job["customer_id"]) and job["cover"] not in FREE_PARTS
            self._insert("cmms_job_parts", {
                "id": new_id("cjp"), "tenant_id": tid, "job_id": job_id, "item_id": item["id"], "warehouse_id": store["id"], "batch_no": batch, "serial_no": serial, "qty": qty,
                "unit_cost": to_decimal(entry["unit_cost"]), "cost": cost, "unit_price": to_decimal(item["selling_price"]), "chargeable": charge, "account_code": account,
                "issued_by": actor, "issued_at": self.now(),
            })
            self._total_parts(tid, job_id)
            self._log(tid, actor, "part_used", "cmms_job", job_id, {"sku": item["sku"], "qty": str(qty), "cost": str(cost)})
        return self.get_job(tid, cid, job_id)

    def return_part(self, tid: str, cid: str, part_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Put unused parts back in the store at the cost they left with."""
        with self.db.transaction(tid):
            part = self._get("cmms_job_parts", tid, part_id, "Spare part", lock=True)
            job = self._my_job(tid, cid, part["job_id"], actor)
            left = to_decimal(part["qty"]) - to_decimal(part["qty_returned"])
            qty = round_qty(number(data["qty"], "Quantity", exclusive=True)) if text(data.get("qty")) else left
            if qty <= 0 or qty > left:
                raise ValueError(f"Only {left.normalize():f} can go back")
            entry = self.inventory.record_stock_movement(
                tid, cid, part["item_id"], part["warehouse_id"], float(qty), unit_cost=float(part["unit_cost"]), movement_type="return", batch_no=part["batch_no"],
                serial_no=part["serial_no"], ref_type="cmms_job", ref_id=job["id"], actor_id=actor)
            value = to_decimal(entry["total_value"])
            self._post_parts(tid, cid, part["account_code"], -value, f"Parts returned from {job['job_no']}", job["id"], actor)
            self._update("cmms_job_parts", tid, part_id, {"qty_returned": to_decimal(part["qty_returned"]) + qty, "cost": to_decimal(part["cost"]) - value})
            self._total_parts(tid, job["id"])
            self._log(tid, actor, "part_returned", "cmms_job", job["id"], {"item_id": part["item_id"], "qty": str(qty)})
        return self.get_job(tid, cid, job["id"])

    def _total_parts(self, tid: str, job_id: str) -> None:
        self._update("cmms_jobs", tid, job_id, {"parts_cost": sum((to_decimal(p["cost"]) for p in self._rows("cmms_job_parts", tid, job_id=job_id)), ZERO)})

    def _post_parts(self, tid: str, cid: str, account: str, value: Decimal, description: str, job_id: str, actor: str) -> None:
        """Move value from stock to the expense account, or back when it is negative."""
        value = round_money(value)
        if not value:
            return
        spend, stock = {"account_code": account, "debit": 0, "credit": 0}, {"account_code": ACC_INVENTORY, "debit": 0, "credit": 0}
        to, back = (spend, stock) if value > 0 else (stock, spend)
        to["debit"] = back["credit"] = float(abs(value))
        self.finance.post_journal_entry(tid, cid, [spend, stock], description, ref_type="cmms_job", ref_id=job_id, actor_id=actor)

    def _store_of(self, tid: str, cid: str, warehouse_id: str) -> Dict[str, Any]:
        stores = [w for w in self.inventory.list_warehouses(tid, cid) if w["warehouse_type"] == "standard"]
        found = next((w for w in stores if (w["id"] == warehouse_id if warehouse_id else w["code"] == "MAIN")), None)
        if not found:
            raise ValueError("Choose a store to take the part from")
        return found

    def _pick_batch(self, tid: str, cid: str, item_id: str, warehouse_id: str, qty: Decimal) -> str:
        """The batch that has been in the store longest and has enough left."""
        left: Dict[str, Decimal] = {}
        for e in reversed(self.inventory.list_ledger(tid, cid, item_id, limit=1_000_000)):
            if e["batch_no"] and e["warehouse_id"] == warehouse_id:
                left[e["batch_no"]] = left.get(e["batch_no"], ZERO) + to_decimal(e["qty_delta"])
        batch = next((b for b, q in left.items() if q >= qty), None)
        if not batch:
            raise ValueError("No single batch in that store has enough. Type the batch number, or take less")
        return batch

    # ── Photos ─────────────────────────────────────────────────────────────
    def add_photo(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        kind, content = read_image(data.get("image"), "photo", 4_000_000)
        with self.db.transaction(tid):
            self._my_job(tid, cid, job_id, actor)
            if len(self._rows("cmms_job_photos", tid, job_id=job_id)) >= MAX_PHOTOS:
                raise ValueError(f"A job can have at most {MAX_PHOTOS} photos")
            photo_id = new_id("cph")
            key = f"cmms/jobs/{job_id}/{photo_id}.{'png' if kind == 'image/png' else 'jpg'}"
            self.storage.put(tid, key, content, kind)
            self._insert("cmms_job_photos", {
                "id": photo_id, "tenant_id": tid, "job_id": job_id, "caption": text(data.get("caption")), "content_type": kind, "storage_key": key, "added_by": actor, "created_at": self.now()})
        return self.get_job(tid, cid, job_id)

    def get_photo(self, tid: str, cid: str, photo_id: str) -> Dict[str, Any]:
        photo = self._get("cmms_job_photos", tid, photo_id, "Photo")
        self._get("cmms_jobs", tid, photo["job_id"], "Job", cid)
        return {"id": photo_id, "caption": photo["caption"], "image": self._image(tid, photo["storage_key"], photo["content_type"])}

    def get_signature(self, tid: str, cid: str, job_id: str) -> Dict[str, Any]:
        job = self._get("cmms_jobs", tid, job_id, "Job", cid)
        if not job["signature_key"]:
            raise KeyError("This job has no signature")
        return {"signed_by": job["signed_by"], "image": self._image(tid, job["signature_key"], "image/png")}

    def _image(self, tid: str, key: str, kind: str) -> str:
        return f"data:{kind};base64,{base64.b64encode(self.storage.get(tid, key)).decode('ascii')}"

    # ── Finishing ──────────────────────────────────────────────────────────
    def complete_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Record what was done and who accepted it. A customer's job needs a signature, or the reason there is none."""
        required(data, work_done="Work done")
        with self.db.transaction(tid):
            job = self._my_job(tid, cid, job_id, actor)
            answers = self._answers(job, data["checklist"]) if "checklist" in data else json.loads(job["checklist"])
            missing = [c["text"] for c in answers if not c.get("result")]
            if missing:
                raise ValueError(f"Finish the checklist first: {', '.join(missing[:3])}{'…' if len(missing) > 3 else ''}")
            values: Dict[str, Any] = {"checklist": answers, "work_done": text(data["work_done"]), "cause": text(data.get("cause"))}
            for_customer = job["cover"] != "internal"
            if text(data.get("signature")):
                if not text(data.get("signed_by")):
                    raise ValueError("Write the name of the person who signed")
                kind, picture = read_image(data["signature"], "signature", 300_000)
                if kind != "image/png":
                    raise ValueError("The signature could not be read")
                values["signature_key"] = f"cmms/jobs/{job_id}/signature.png"
                self.storage.put(tid, values["signature_key"], picture, kind)
            elif for_customer and not text(data.get("unsigned_reason")):
                raise ValueError("Ask the customer to sign, or give the reason there is no signature")
            values.update(signed_by=text(data.get("signed_by")), unsigned_reason="" if "signature_key" in values else text(data.get("unsigned_reason")))
            self._close_visit(tid, job_id)
            spent = sum(v["minutes"] for v in self._rows("cmms_job_visits", tid, job_id=job_id))
            minutes = whole(data["labour_minutes"], "Working time", 0, 60000) if text(data.get("labour_minutes")) else spent
            rate = to_decimal(self.settings(tid, cid)["labour_cost_rate"])
            running_at = moment(data["running_since"], "Running again since") if text(data.get("running_since")) else self.now()
            values.update(self._restart_asset(tid, cid, job, running_at, actor))
            values.update(labour_minutes=minutes, labour_cost=round_money(rate * minutes / 60), status="completed", completed_by=actor, completed_at=self.now(), assigned_to=job["assigned_to"] or actor)
            self._update("cmms_jobs", tid, job_id, values)
            self._after_job(tid, job, done=True)
            if job["ticket_id"]:
                self._ticket_event(tid, job["ticket_id"], actor, f"{job['job_no']} completed: {values['work_done']}")
                others = [j for j in self._rows("cmms_jobs", tid, ticket_id=job["ticket_id"]) if j["id"] != job_id and j["status"] in OPEN_JOBS]
                if data.get("resolve_ticket", True) and not others:
                    self._resolve(tid, cid, job["ticket_id"], values["work_done"], actor)
            self._log(tid, actor, "job_completed", "cmms_job", job_id, {"minutes": minutes, "signed_by": values["signed_by"]})
        return self.get_job(tid, cid, job_id)

    def reopen_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Send a completed job back because the work is not good enough."""
        required(data, reason="Reason")
        with self.db.transaction(tid):
            job = self._get("cmms_jobs", tid, job_id, "Job", cid, lock=True)
            if job["status"] != "completed":
                raise ValueError("Only a completed job that is not closed yet can go back")
            self._update("cmms_jobs", tid, job_id, {"status": "on_hold", "hold_reason": f"Sent back: {text(data['reason'])}", "signature_key": "", "signed_by": "", "completed_at": None, "completed_by": None})
            self._log(tid, actor, "job_sent_back", "cmms_job", job_id, {"reason": text(data["reason"])})
        return self.get_job(tid, cid, job_id)

    def close_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Approve the finished job. With `bill`, raise the customer's invoice for the amounts given."""
        with self.db.transaction(tid):
            self._get("cmms_jobs", tid, job_id, "Job", cid, lock=True)
            job = self.get_job(tid, cid, job_id)
            if job["status"] != "completed":
                raise ValueError(f"{job['job_no']} is {job['status'].replace('_', ' ')}. Only a completed job can be closed")
            values: Dict[str, Any] = {"status": "closed", "closed_at": self.now()}
            if data.get("bill"):
                invoice = self._bill_job(tid, cid, job, data, actor)
                values.update(invoice_id=invoice["id"], invoice_no=invoice["invoice_no"])
            self._update("cmms_jobs", tid, job_id, values)
            self._log(tid, actor, "job_closed", "cmms_job", job_id, {"invoice_no": values.get("invoice_no", "")})
        closed = self.get_job(tid, cid, job_id)
        self.events.publish(events_schema.CMMS_WORK_ORDER_CLOSED, {
            "job_id": job_id, "job_no": closed["job_no"], "kind": closed["kind"], "company_id": cid, "asset_id": closed["asset_id"], "customer_id": closed["customer_id"], "invoice_id": closed["invoice_id"],
            "parts_cost": closed["parts_cost"], "labour_cost": closed["labour_cost"], "downtime_minutes": closed["downtime_minutes"],
        }, tenant_id=tid)
        return closed

    def _bill_job(self, tid: str, cid: str, job: Dict[str, Any], data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        if job["cover"] == "internal" or not job["customer_id"]:
            raise ValueError("Only a job for a customer in the customer list can be billed")
        settings, due = self.settings(tid, cid), job["charges"]
        service = {"qty": 1, "tax_rate": settings["tax_rate"], "account_code": ACC_SERVICE, "hsn_sac": settings["sac_code"]}
        bill = []
        for key, label in (("labour", f"Service work, {job['job_no']}: {job['title']}"), ("visit", "Visit charge")):
            amount = round_money(number(data.get(key, due[key]), "Amount"))
            if amount:
                bill.append({**service, "description": label, "unit_price": amount})
        for p in job["parts"]:
            if p["chargeable"] and p["qty_used"] > 0 and p["unit_price"] > 0:
                item = self.inventory.get_item(tid, p["item_id"]) or {}
                bill.append({"item_id": p["item_id"], "description": p["item_name"], "qty": p["qty_used"], "unit_price": p["unit_price"], "tax_rate": p["tax_rate"], "account_code": ACC_SALES, "hsn_sac": item.get("hsn_sac", "")})
        if not bill:
            raise ValueError("There is nothing to bill on this job")
        return self._invoice(tid, cid, job["customer_id"], bill, ("cmms_job", job["id"]), actor)
