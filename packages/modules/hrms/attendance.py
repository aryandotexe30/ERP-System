from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.modules.hrms.common import (
    ZERO, HRBase, choice, clock, days_between, iso_date, month, month_range, new_id, number, required, text, to_decimal, utc_now_iso,
)

STATUSES = ("present", "half_day", "absent")
MAX_PUNCHES = 20000


def _minutes(value: str) -> int:
    return int(value[:2]) * 60 + int(value[3:5])


def _distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return round(2 * 6371000 * math.asin(math.sqrt(a)))


class AttendanceMixin(HRBase):
    """Shifts, rosters, holidays, punches and the daily record."""

    # ── Shifts, sites and holidays ─────────────────────────────────────────
    def list_shifts(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [self._shift(s) for s in self._rows("hrms_shifts", tid, "name", company_id=cid)]

    @staticmethod
    def _shift(row: Dict[str, Any]) -> Dict[str, Any]:
        out = {k: v for k, v in row.items() if not k.endswith("_json")}
        out["weekly_offs"], out["off_saturdays"] = json.loads(row["weekly_offs_json"]), json.loads(row["off_saturdays_json"])
        length = (_minutes(row["end_time"]) - _minutes(row["start_time"])) % 1440
        out["hours"] = round((length - row["break_minutes"]) / 60, 2)
        return out

    def save_shift(self, tid: str, cid: str, data: Dict[str, Any], actor: str, shift_id: Optional[str] = None) -> Dict[str, Any]:
        required(data, name="Shift name", start_time="Start", end_time="End")
        offs = sorted({int(number(d, "Weekly off", 0, maximum=6)) for d in data.get("weekly_offs") or []})
        saturdays = sorted({int(number(d, "Saturday off", 1, maximum=5)) for d in data.get("off_saturdays") or []})
        values = {
            "name": text(data["name"]), "start_time": clock(data["start_time"], "Start"), "end_time": clock(data["end_time"], "End"),
            "break_minutes": int(number(data.get("break_minutes"), "Break", maximum=600)), "grace_minutes": int(number(data.get("grace_minutes", 10), "Grace", maximum=600)),
            "half_day_hours": number(data.get("half_day_hours", 4), "Hours for a half day", maximum=24), "full_day_hours": number(data.get("full_day_hours", 7), "Hours for a full day", maximum=24),
            "weekly_offs_json": offs, "off_saturdays_json": saturdays,
        }
        if values["start_time"] == values["end_time"]:
            raise ValueError("A shift cannot start and end at the same time")
        if values["half_day_hours"] > values["full_day_hours"]:
            raise ValueError("A half day cannot need more hours than a full day")
        if len(offs) == 7:
            raise ValueError("A shift needs at least one working day")
        if self._shift({**values, "weekly_offs_json": "[]", "off_saturdays_json": "[]"})["hours"] < float(values["full_day_hours"]):
            raise ValueError("The shift is shorter than the hours needed for a full day")
        with self.db.transaction(tid):
            clash = self._rows("hrms_shifts", tid, company_id=cid, name=values["name"])
            if clash and clash[0]["id"] != shift_id:
                raise ValueError(f"There is already a shift called {values['name']}")
            if shift_id:
                self._get("hrms_shifts", tid, shift_id, "Shift", cid)
                self._update("hrms_shifts", tid, shift_id, values)
            else:
                shift_id = new_id("shf")
                self._insert("hrms_shifts", {"id": shift_id, "tenant_id": tid, "company_id": cid, **values, "created_at": utc_now_iso()})
            self._log(tid, actor, "shift.saved", "hrms_shift", shift_id, {"name": values["name"]})
        return self._shift(self._get("hrms_shifts", tid, shift_id, "Shift"))

    def list_sites(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._rows("hrms_sites", tid, "name", company_id=cid)

    def create_site(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, name="Name", latitude="Latitude", longitude="Longitude")
        with self.db.transaction(tid):
            if self._rows("hrms_sites", tid, company_id=cid, name=text(data["name"])):
                raise ValueError(f"There is already a site called {text(data['name'])}")
            site_id = new_id("site")
            self._insert("hrms_sites", {
                "id": site_id, "tenant_id": tid, "company_id": cid, "name": text(data["name"]), "latitude": float(number(data["latitude"], "Latitude", -90, maximum=90)),
                "longitude": float(number(data["longitude"], "Longitude", -180, maximum=180)), "radius_m": int(number(data.get("radius_m") or 200, "Radius", 20, maximum=50000)), "created_at": utc_now_iso()})
            self._log(tid, actor, "site.created", "hrms_site", site_id, {"name": text(data["name"])})
        return self._get("hrms_sites", tid, site_id, "Work site")

    def list_holidays(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._rows("hrms_holidays", tid, "holiday_date", company_id=cid)

    def add_holiday(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, holiday_date="Date", name="Name")
        day, state = iso_date(data["holiday_date"], "Date"), text(data.get("state_code"))
        with self.db.transaction(tid):
            if self._rows("hrms_holidays", tid, company_id=cid, holiday_date=day, state_code=state):
                raise ValueError("There is already a holiday on this date")
            self._refuse_posted_month(tid, cid, day)
            holiday_id = new_id("hol")
            self._insert("hrms_holidays", {"id": holiday_id, "tenant_id": tid, "company_id": cid, "holiday_date": day, "name": text(data["name"]), "state_code": state})
            self._log(tid, actor, "holiday.added", "hrms_holiday", holiday_id, {"date": day})
        return self._get("hrms_holidays", tid, holiday_id, "Holiday")

    def remove_holiday(self, tid: str, cid: str, holiday_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("hrms_holidays", tid, holiday_id, "Holiday", cid)
            self._refuse_posted_month(tid, cid, row["holiday_date"])
            self.db.execute("DELETE FROM hrms_holidays WHERE tenant_id = ? AND id = ?", (tid, holiday_id))
            self._log(tid, actor, "holiday.removed", "hrms_holiday", holiday_id, {"date": row["holiday_date"]})
        return {"status": "removed"}

    # ── Roster ─────────────────────────────────────────────────────────────
    def set_roster(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Plan a shift, or a day off, for some people over some dates. shift: an id, 'off', or 'default' to clear the plan."""
        required(data, employee_ids="People", from_date="From", to_date="To", shift="Shift")
        start, end = (dt.date.fromisoformat(iso_date(data[k], label)) for k, label in (("from_date", "From"), ("to_date", "To")))
        if end < start or (end - start).days > 92:
            raise ValueError("Choose dates in order, at most three months at a time")
        shift = data["shift"]
        with self.db.transaction(tid):
            shift_id = None if shift in ("off", "default") else self._get("hrms_shifts", tid, shift, "Shift", cid)["id"]
            for employee_id in data["employee_ids"]:
                self._employee(tid, employee_id, cid)
                for bound in (start, end):
                    self._refuse_locked(tid, cid, employee_id, bound.isoformat())
                self.db.execute("DELETE FROM hrms_roster WHERE tenant_id = ? AND employee_id = ? AND work_date >= ? AND work_date <= ?", (tid, employee_id, start.isoformat(), end.isoformat()))
                if shift != "default":
                    for day in days_between(start, end):
                        self._insert("hrms_roster", {"id": new_id("ros"), "tenant_id": tid, "employee_id": employee_id, "work_date": day.isoformat(), "shift_id": shift_id})
            self._log(tid, actor, "roster.set", "hrms_roster", start.isoformat(), {"people": len(data["employee_ids"]), "to": end.isoformat()})
        return {"status": "saved"}

    def roster(self, tid: str, cid: str, start_text: str) -> Dict[str, Any]:
        """A week of planned shifts."""
        start = dt.date.fromisoformat(iso_date(start_text, "From"))
        week = days_between(start, start + dt.timedelta(days=6))
        shifts = {s["id"]: s for s in self.list_shifts(tid, cid)}
        people = []
        for e in self._rows("hrms_employees", tid, "full_name", company_id=cid, status="active"):
            days = self.day_records(tid, cid, e, week[0], week[-1])
            people.append({"id": e["id"], "full_name": e["full_name"], "designation": e["designation"], "days": [
                {"date": d["date"], "state": d["state"] if d["state"] in ("out", "holiday", "weekly_off", "leave", "unpaid_leave") else "work",
                 "shift": shifts.get(d["shift_id"], {}).get("name", "")} for d in days]})
        return {"dates": [d.isoformat() for d in week], "people": people}

    # ── Punches ────────────────────────────────────────────────────────────
    def import_punches(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Read times from a biometric device: rows of {device_id, time}, or CSV text with those two columns. Repeats are ignored."""
        rows = data.get("rows")
        if rows is None:
            lines = list(csv.reader(io.StringIO(text(data.get("csv")))))
            if len(lines) > 1 and not any(ch.isdigit() for ch in "".join(lines[0][1:2])):
                lines = lines[1:]
            rows = [{"device_id": r[0], "time": " ".join(c.strip() for c in r[1:3])} for r in lines if len(r) >= 2]
        if not isinstance(rows, list) or not rows:
            raise ValueError("No times found. Each line needs a device ID and a date with time, such as 101, 2026-12-01 09:02")
        if len(rows) > MAX_PUNCHES:
            raise ValueError(f"Send at most {MAX_PUNCHES} lines at a time")
        people: Dict[str, Dict[str, Any]] = {}
        for e in self._rows("hrms_employees", tid, company_id=cid):
            people[e["employee_no"]] = e
            if e["biometric_id"]:
                people[e["biometric_id"]] = e
        added, repeated, problems, touched = 0, 0, [], set()
        with self.db.transaction(tid):
            for n, row in enumerate(rows, 1):
                code = text(row.get("device_id")) if isinstance(row, dict) else ""
                try:
                    if code not in people:
                        raise ValueError(f"no employee has the ID {code or '(empty)'}")
                    at = self._punch_time(row.get("time"))
                    day = self._add_punch(tid, cid, people[code], at, "biometric")
                    if day:
                        added += 1
                        touched.add((people[code]["id"], day))
                    else:
                        repeated += 1
                except ValueError as exc:
                    problems.append(f"Line {n}: {exc}")
            for employee_id, day in touched:
                self._recompute(tid, cid, self._employee(tid, employee_id), day)
            self._log(tid, actor, "punches.imported", "hrms_punch", cid, {"added": added})
        return {"added": added, "repeated": repeated, "problems": problems[:50], "problem_count": len(problems)}

    @staticmethod
    def _punch_time(value: Any) -> dt.datetime:
        raw = text(value)
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
            try:
                return dt.datetime.strptime(raw, fmt)
            except ValueError:
                continue
        raise ValueError(f"cannot read the time '{raw}'")

    def _add_punch(self, tid: str, cid: str, e: Dict[str, Any], at: dt.datetime, source: str, place: Optional[Dict[str, Any]] = None) -> Optional[str]:
        """Store a punch and return the working day it belongs to, or None if it is already there."""
        if at > self.local_now(tid, cid) + dt.timedelta(minutes=10):
            raise ValueError("this time is in the future")
        stamp = at.isoformat(timespec="seconds")
        if self._rows("hrms_punches", tid, employee_id=e["id"], punched_at=stamp):
            return None
        day = self._punch_day(tid, cid, e, at)
        if day < e["joined_on"] or (e["exit_date"] and day > e["exit_date"]):
            raise ValueError(f"{e['full_name']} was not employed on {day}")
        self._refuse_locked(tid, cid, e["id"], day)
        self._insert("hrms_punches", {"id": new_id("pun"), "tenant_id": tid, "employee_id": e["id"], "punched_at": stamp, "work_date": day, "source": source, **(place or {}), "created_at": utc_now_iso()})
        return day

    def _shift_on(self, tid: str, e: Dict[str, Any], day: str) -> Optional[Dict[str, Any]]:
        planned = self._rows("hrms_roster", tid, employee_id=e["id"], work_date=day)
        shift_id = (planned[0]["shift_id"] if planned else None) or e["shift_id"]
        return self._shift(self._get("hrms_shifts", tid, shift_id, "Shift")) if shift_id else None

    def _punch_day(self, tid: str, cid: str, e: Dict[str, Any], at: dt.datetime) -> str:
        """The day a punch counts for. After a night shift, a morning punch belongs to the day before."""
        before = (at.date() - dt.timedelta(days=1)).isoformat()
        shift = self._shift_on(tid, e, before)
        if shift and shift["end_time"] < shift["start_time"]:
            own = self._shift_on(tid, e, at.date().isoformat())
            limit = _minutes(shift["end_time"]) + 360
            if own:
                limit = min(limit, max(_minutes(shift["end_time"]) + 60, _minutes(own["start_time"]) - 120))
            if at.hour * 60 + at.minute <= limit:
                return before
        return at.date().isoformat()

    def _recompute(self, tid: str, cid: str, e: Dict[str, Any], day: str) -> None:
        """Work out the day from its punches. A record typed by HR or corrected on request is kept."""
        existing = self._rows("hrms_attendance", tid, employee_id=e["id"], work_date=day)
        if existing and existing[0]["source"] != "punches":
            return
        times = [r["punched_at"] for r in self._rows("hrms_punches", tid, "punched_at", employee_id=e["id"], work_date=day)]
        if times:
            self._write_day(tid, cid, e, day, times[0], times[-1] if len(times) > 1 else "", "punches")

    def _write_day(self, tid: str, cid: str, e: Dict[str, Any], day: str, first: str, last: str, source: str, status: str = "", note: str = "") -> None:
        shift = self._shift_on(tid, e, day)
        worked, late, overtime, net_minutes = Decimal(0), 0, 0, 0
        if first and last:
            start, end = dt.datetime.fromisoformat(first), dt.datetime.fromisoformat(last)
            minutes = int((end - start).total_seconds() // 60)
            pause = shift["break_minutes"] if shift and minutes > shift["break_minutes"] + 240 else 0
            net_minutes = minutes - pause
            worked = (Decimal(net_minutes) / 60).quantize(Decimal("0.01"))
        if shift:
            midnight = dt.datetime.fromisoformat(day)
            off = self.day_records(tid, cid, e, midnight.date(), midnight.date())[0]["state"] in ("weekly_off", "holiday")
            if first and not off:
                behind = int((dt.datetime.fromisoformat(first) - midnight).total_seconds() // 60) - _minutes(shift["start_time"])
                late = behind if behind > shift["grace_minutes"] else 0
            extra = net_minutes - (0 if off else round(shift["hours"] * 60))
            overtime = extra if e["overtime_eligible"] and extra >= self.get_settings(tid, cid)["overtime_minimum_minutes"] else 0
            if not status:
                # One punch only: counted as present and shown as a missing punch, so HR can correct it.
                status = "present" if not last or off or worked >= to_decimal(shift["full_day_hours"]) else "half_day" if worked >= to_decimal(shift["half_day_hours"]) else "absent"
        old = self._rows("hrms_attendance", tid, employee_id=e["id"], work_date=day)
        approved = min(old[0]["overtime_approved"], overtime) if old else 0
        self.db.execute("DELETE FROM hrms_attendance WHERE tenant_id = ? AND employee_id = ? AND work_date = ?", (tid, e["id"], day))
        self._insert("hrms_attendance", {
            "id": new_id("att"), "tenant_id": tid, "employee_id": e["id"], "work_date": day, "status": status or "present", "check_in": first, "check_out": last, "hours": worked,
            "late_minutes": late, "overtime_minutes": overtime, "overtime_approved": approved, "source": source, "note": note, "updated_at": utc_now_iso()})

    def check_in_out(self, tid: str, cid: str, employee: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        """A person's own check-in from their phone or computer. The location comes from the browser."""
        now = self.local_now(tid, cid)
        place: Dict[str, Any] = {}
        site = self._get("hrms_sites", tid, employee["site_id"], "Work site") if employee["site_id"] else None
        if data.get("latitude") is not None and data.get("longitude") is not None:
            place = {"latitude": float(number(data["latitude"], "Latitude", -90, maximum=90)), "longitude": float(number(data["longitude"], "Longitude", -180, maximum=180))}
        if site:
            settings = self.get_settings(tid, cid)
            away = True
            if place:
                place["distance_m"] = _distance_m(place["latitude"], place["longitude"], site["latitude"], site["longitude"])
                away = place["distance_m"] > site["radius_m"]
            if away and settings["outside_site"] == "refuse":
                raise ValueError(f"You are {place['distance_m']} m from {site['name']}. Check in when you are there" if place else "Allow location access to check in")
            place["outside_site"] = int(away)
        with self.db.transaction(tid):
            recent = self.db.fetchone("SELECT MAX(punched_at) AS at FROM hrms_punches WHERE tenant_id = ? AND employee_id = ?", (tid, employee["id"]))
            if recent and recent["at"] and now - dt.datetime.fromisoformat(recent["at"]) < dt.timedelta(minutes=1):
                raise ValueError("You have just checked in or out. Wait a minute")
            day = self._add_punch(tid, cid, employee, now, "self", place)
            self._recompute(tid, cid, employee, str(day))
        return {"at": now.isoformat(), "work_date": day, "outside_site": bool(place.get("outside_site"))}

    # ── Daily record ───────────────────────────────────────────────────────
    def mark_attendance(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """HR sets the day for one or more people. This replaces what the punches say."""
        required(data, employee_ids="People", work_date="Date", status="Status")
        day, status = iso_date(data["work_date"], "Date"), choice(data["status"], "Status", (*STATUSES, "clear"))
        if day > self.today(tid, cid).isoformat():
            raise ValueError("Attendance cannot be marked for a future date")
        with self.db.transaction(tid):
            for employee_id in data["employee_ids"]:
                e = self._employee(tid, employee_id, cid)
                if day < e["joined_on"] or (e["exit_date"] and day > e["exit_date"]):
                    raise ValueError(f"{e['full_name']} was not employed on {day}")
                self._refuse_locked(tid, cid, employee_id, day)
                if status == "clear":
                    self.db.execute("DELETE FROM hrms_attendance WHERE tenant_id = ? AND employee_id = ? AND work_date = ?", (tid, employee_id, day))
                    self._recompute(tid, cid, e, day)
                    continue
                first, last = self._day_times(day, data.get("check_in"), data.get("check_out"))
                self._write_day(tid, cid, e, day, first, last, "manual", status, text(data.get("note")))
            self._log(tid, actor, "attendance.marked", "hrms_attendance", day, {"people": len(data["employee_ids"]), "status": status})
        return {"status": "saved"}

    @staticmethod
    def _day_times(day: str, check_in: Any, check_out: Any) -> List[str]:
        first = f"{day}T{clock(check_in, 'Time in')}:00" if check_in else ""
        last = f"{day}T{clock(check_out, 'Time out')}:00" if check_out else ""
        if first and last and last <= first:  # past midnight
            last = (dt.datetime.fromisoformat(last) + dt.timedelta(days=1)).isoformat()
        return [first, last]

    def approve_overtime(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Approve minutes of overtime for one day, or everything recorded in a month."""
        with self.db.transaction(tid):
            if data.get("period"):
                start, end = (d.isoformat() for d in month_range(month(data["period"])))
                people = {e["id"] for e in self._rows("hrms_employees", tid, company_id=cid)}
                rows = [r for r in self._between("hrms_attendance", tid, "work_date", start, end) if r["employee_id"] in people and r["overtime_minutes"] > r["overtime_approved"]
                        and not self._is_locked(tid, cid, r["employee_id"], r["work_date"])]
                for r in rows:
                    self._update("hrms_attendance", tid, r["id"], {"overtime_approved": r["overtime_minutes"]})
            else:
                rows = [self._get("hrms_attendance", tid, data.get("attendance_id"), "Attendance record")]
                self._employee(tid, rows[0]["employee_id"], cid)
                self._refuse_locked(tid, cid, rows[0]["employee_id"], rows[0]["work_date"])
                minutes = int(number(data.get("minutes"), "Minutes"))
                if minutes > rows[0]["overtime_minutes"]:
                    raise ValueError(f"Only {rows[0]['overtime_minutes']} minutes were recorded")
                self._update("hrms_attendance", tid, rows[0]["id"], {"overtime_approved": minutes})
            self._log(tid, actor, "overtime.approved", "hrms_attendance", str(data.get("period") or rows[0]["id"]), {"days": len(rows)})
        return {"days": len(rows)}

    def day_records(self, tid: str, cid: str, e: Dict[str, Any], start: dt.date, end: dt.date) -> List[Dict[str, Any]]:
        """What each day was for one person: worked, off, on leave or away, and how much of it is unpaid."""
        s, f = start.isoformat(), end.isoformat()
        settings = self.get_settings(tid, cid)
        shifts = {x["id"]: x for x in self.list_shifts(tid, cid)}
        roster = {r["work_date"]: r["shift_id"] for r in self._between("hrms_roster", tid, "work_date", s, f, employee_id=e["id"])}
        marks = {r["work_date"]: r for r in self._between("hrms_attendance", tid, "work_date", s, f, employee_id=e["id"])}
        holidays = {h["holiday_date"]: h["name"] for h in self._between("hrms_holidays", tid, "holiday_date", s, f, company_id=cid) if h["state_code"] in ("", e["work_state"])}
        leave = self._leave_days(tid, e["id"], s, f)
        today = self.today(tid, cid).isoformat()
        out = []
        for d in days_between(start, end):
            key = d.isoformat()
            shift = shifts.get(roster.get(key) or e["shift_id"] or "")
            if key in roster:
                off = roster[key] is None
            elif shift:
                off = d.weekday() in shift["weekly_offs"] or (d.weekday() == 5 and (d.day + 6) // 7 in shift["off_saturdays"])
            else:
                off = d.weekday() == 6
            mark = marks.get(key)
            rec: Dict[str, Any] = {
                "date": key, "shift_id": (shift or {}).get("id"), "state": "", "unpaid": ZERO, "off": off or key in holidays, "holiday": holidays.get(key, ""),
                "leave_code": "", "attendance_id": None, "check_in": "", "check_out": "", "hours": 0.0, "late_minutes": 0, "overtime_minutes": 0, "overtime_approved": 0, "source": "", "note": "", "missing_punch": False}
            if mark:
                rec.update({k: mark[k] for k in ("check_in", "check_out", "late_minutes", "overtime_minutes", "overtime_approved", "source", "note")})
                rec.update(attendance_id=mark["id"], hours=float(mark["hours"]), missing_punch=mark["source"] == "punches" and not mark["check_out"] and key < today)
            if key < e["joined_on"] or (e["exit_date"] and key > e["exit_date"]):
                rec["state"] = "out"
            elif rec["off"]:
                rec["state"] = "present" if mark and mark["status"] != "absent" else "holiday" if key in holidays else "weekly_off"
            else:
                share, paid, code = leave.get(key, (ZERO, True, ""))
                rec["leave_code"] = code
                if mark:
                    worked = {"present": Decimal(1), "half_day": Decimal("0.5"), "absent": ZERO}[mark["status"]]
                else:
                    counted = not e["track_attendance"] or settings["unmarked_day"] == "present" or key >= today
                    worked = Decimal(1) - share if counted else ZERO
                rec["unpaid"] = Decimal(1) - min(Decimal(1), worked + (share if paid else ZERO))
                if share == 1 and worked < 1:
                    rec["state"] = "leave" if paid else "unpaid_leave"
                elif mark:
                    rec["state"] = mark["status"]
                elif share:
                    rec["state"] = "half_leave"
                else:
                    rec["state"] = "unmarked" if e["track_attendance"] else "present"
            out.append(rec)
        return out

    def working_time(self, tid: str, cid: str, employee_id: str, start: str, end: str) -> Dict[str, Tuple[int, str]]:
        """For other modules that plan work: minutes a person is due to work on each day, and a word for a day they are not in.

        The word never says why someone is on leave.
        """
        e = self._employee(tid, employee_id, cid)
        sizes = {s["id"]: (_minutes(s["end_time"]) - _minutes(s["start_time"])) % 1440 - int(s["break_minutes"]) for s in self.list_shifts(tid, cid)}
        words = {"out": "not employed", "holiday": "holiday", "weekly_off": "day off", "leave": "away", "unpaid_leave": "away", "absent": "away", "half_day": "half day", "half_leave": "half day"}
        out = {}
        for rec in self.day_records(tid, cid, e, dt.date.fromisoformat(start), dt.date.fromisoformat(end)):
            full = 0 if rec["off"] else sizes.get(rec["shift_id"], 480)
            word = words.get(rec["state"], "")
            out[rec["date"]] = (full // 2 if word == "half day" else 0 if word else full, word)
        return out

    def leave_asked_for(self, tid: str, cid: str, start: str, end: str) -> List[Dict[str, str]]:
        """Leave that is not decided yet, without the reason."""
        return [{"employee_id": r["employee_id"], "from_date": max(r["from_date"], start), "to_date": min(r["to_date"], end)}
                for r in self._rows("hrms_leave_requests", tid, "from_date", company_id=cid, status="pending") if r["from_date"] <= end and r["to_date"] >= start]

    def day_summary(self, tid: str, cid: str, e: Dict[str, Any], period: str) -> Dict[str, Any]:
        start, end = month_range(period)
        days = self.day_records(tid, cid, e, start, end)
        settings = self.get_settings(tid, cid)
        today = self.today(tid, cid).isoformat()
        late = sum(1 for d in days if d["late_minutes"])
        per = settings["late_marks_per_half_day"]
        penalty = Decimal(late // per) / 2 if per else ZERO
        unpaid = sum((d["unpaid"] for d in days), ZERO)
        return {
            "days": days, "late_days": late, "late_penalty": penalty, "unpaid_days": unpaid,
            "out_days": sum(1 for d in days if d["state"] == "out"), "out_working_days": sum(1 for d in days if d["state"] == "out" and not d["off"]),
            "present": sum((Decimal(1) if d["state"] == "present" else Decimal("0.5") if d["state"] == "half_day" else ZERO for d in days), ZERO),
            "unmarked": sum(1 for d in days if d["state"] == "unmarked" and d["date"] < today), "missing_punches": sum(1 for d in days if d["missing_punch"]),
            "overtime_approved": sum(d["overtime_approved"] for d in days), "overtime_waiting": sum(max(0, d["overtime_minutes"] - d["overtime_approved"]) for d in days),
        }

    def attendance_register(self, tid: str, cid: str, period: str) -> Dict[str, Any]:
        month(period)
        start, end = month_range(period)
        out = []
        for e in self._rows("hrms_employees", tid, "full_name", company_id=cid):
            if e["joined_on"] > end.isoformat() or (e["exit_date"] and e["exit_date"] < start.isoformat()):
                continue
            s = self.day_summary(tid, cid, e, period)
            out.append({"id": e["id"], "employee_no": e["employee_no"], "full_name": e["full_name"], "days": s["days"],
                        **{k: float(v) for k, v in s.items() if k != "days"}})
        return {"period": period, "people": out}

    def attendance_day(self, tid: str, cid: str, day_text: str) -> Dict[str, Any]:
        day = dt.date.fromisoformat(iso_date(day_text, "Date"))
        shifts = {s["id"]: s["name"] for s in self.list_shifts(tid, cid)}
        rows = []
        for e in self._rows("hrms_employees", tid, "full_name", company_id=cid):
            rec = self.day_records(tid, cid, e, day, day)[0]
            if rec["state"] == "out":
                continue
            away = self.db.fetchone("SELECT MAX(outside_site) AS n FROM hrms_punches WHERE tenant_id = ? AND employee_id = ? AND work_date = ?", (tid, e["id"], rec["date"]))
            rows.append({"id": e["id"], "employee_no": e["employee_no"], "full_name": e["full_name"], "designation": e["designation"], **rec,
                         "shift": shifts.get(rec["shift_id"], ""), "outside_site": bool(away and away["n"])})
        return {"date": day.isoformat(), "people": rows}

    # ── Corrections ────────────────────────────────────────────────────────
    def request_correction(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, work_date="Date", check_in="Time in", check_out="Time out", reason="Reason")
        day = iso_date(data["work_date"], "Date")
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            if day > self.today(tid, cid).isoformat() or day < e["joined_on"]:
                raise ValueError("Choose a past working day")
            self._refuse_locked(tid, cid, employee_id, day)
            if self._rows("hrms_corrections", tid, employee_id=employee_id, work_date=day, status="pending"):
                raise ValueError("A correction for this day is already waiting")
            row_id = new_id("cor")
            self._insert("hrms_corrections", {"id": row_id, "tenant_id": tid, "company_id": cid, "employee_id": employee_id, "work_date": day, "check_in": clock(data["check_in"], "Time in"),
                                              "check_out": clock(data["check_out"], "Time out"), "reason": text(data["reason"]), "created_at": utc_now_iso()})
            self._log(tid, actor, "correction.requested", "hrms_correction", row_id, {"date": day})
            self._notify_manager(tid, e, "Attendance correction to approve", f"{e['full_name']} asked to correct {day}.")
        return self._get("hrms_corrections", tid, row_id, "Correction")

    def decide_correction(self, tid: str, cid: str, row_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        decision = choice(data.get("decision"), "Decision", ("approved", "rejected"))
        with self.db.transaction(tid):
            row = self._get("hrms_corrections", tid, row_id, "Correction", cid)
            if row["status"] != "pending":
                raise ValueError("This correction has already been decided")
            e = self._employee(tid, row["employee_id"])
            self._refuse_own(e, actor)
            if decision == "approved":
                self._refuse_locked(tid, cid, e["id"], row["work_date"])
                first, last = self._day_times(row["work_date"], row["check_in"], row["check_out"])
                self._write_day(tid, cid, e, row["work_date"], first, last, "correction", note=row["reason"])
            self._update("hrms_corrections", tid, row_id, {"status": decision, "decided_by": actor, "decided_at": utc_now_iso(), "decision_note": text(data.get("note"))})
            self._log(tid, actor, f"correction.{decision}", "hrms_correction", row_id)
            self._notify(tid, e["user_id"], f"Attendance correction {decision}", f"Your correction for {row['work_date']} was {decision}.")
        return self._get("hrms_corrections", tid, row_id, "Correction")

    # ── Guards shared with leave and payroll ───────────────────────────────
    def _refuse_own(self, employee: Dict[str, Any], actor: str) -> None:
        """Nobody decides on their own pay or requests, except the owner, who may have no one above them."""
        if employee["user_id"] and employee["user_id"] == actor and "*" not in self.auth.get_user_permissions(employee["tenant_id"], actor):
            raise PermissionError("Someone else has to do this for your own record")

    def _notify_manager(self, tid: str, e: Dict[str, Any], subject: str, body: str) -> None:
        if e["manager_id"]:
            self._notify(tid, self._employee(tid, e["manager_id"])["user_id"], subject, body)

    def _is_locked(self, tid: str, cid: str, employee_id: str, day: str) -> bool:
        return bool(self.db.fetchone(
            "SELECT s.id FROM hrms_payslips s JOIN hrms_pay_runs r ON r.id = s.run_id AND r.tenant_id = s.tenant_id "
            "WHERE s.tenant_id = ? AND s.employee_id = ? AND s.period = ? AND r.status <> 'draft'", (tid, employee_id, day[:7])))

    def _refuse_locked(self, tid: str, cid: str, employee_id: str, day: str) -> None:
        if self._is_locked(tid, cid, employee_id, day):
            raise ValueError(f"Salary for {day[:7]} has been approved, so this month cannot change")

    def _refuse_posted_month(self, tid: str, cid: str, day: str) -> None:
        if self.db.fetchone("SELECT id FROM hrms_pay_runs WHERE tenant_id = ? AND company_id = ? AND period = ? AND status <> 'draft'", (tid, cid, day[:7])):
            raise ValueError(f"Salary for {day[:7]} has been approved, so this month cannot change")
