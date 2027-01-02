from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.core.utils import new_id, to_decimal, today_iso, utc_now_iso
from packages.modules.po_automation import planner
from packages.modules.po_automation.catalogue import CatalogueMixin
from packages.modules.po_automation.workforce import Centre, Crew, Given, Person

OPEN_JOBS = "'pending', 'running', 'paused'"
BOARD_DAYS = 14


class PeopleMixin(CatalogueMixin):
    """Who can run each work centre, who is at work, and whose name is on what. Staff, shifts and leave come from HR."""

    def _staff(self, tid: str, cid: str) -> Dict[str, Dict[str, Any]]:
        """Everyone who works here now, without pay or personal details."""
        hrms = self.services.get("hrms")
        return {e["id"]: e for e in hrms.list_employees(tid, cid, include_exited=False)} if hrms else {}

    def _centre_rows(self, tid: str, cid: str) -> Tuple[Dict[str, List[str]], Dict[str, int]]:
        listed: Dict[str, List[str]] = {}
        for row in self._rows("poa_crew", tid, "employee_id", company_id=cid):
            listed.setdefault(row["work_center_id"], []).append(row["employee_id"])
        return listed, {r["work_center_id"]: int(r["people"]) for r in self._rows("poa_centres", tid, company_id=cid)}

    def _given(self, tid: str, cid: str) -> List[Given]:
        """Work with a name on it that is not finished yet."""
        rows = self.db.fetchall(
            "SELECT w.employee_id, w.work_center_id, w.work_date, w.minutes, o.wo_no FROM poa_work w JOIN mfg_job_cards j ON j.id = w.job_card_id JOIN mfg_work_orders o ON o.id = j.wo_id "
            f"WHERE w.tenant_id = ? AND w.company_id = ? AND w.work_date >= ? AND j.status IN ({OPEN_JOBS}) ORDER BY w.work_date, w.id", (tid, cid, today_iso()))
        return [Given(r["employee_id"], r["work_center_id"], r["work_date"], to_decimal(r["minutes"]), r["wo_no"]) for r in rows]

    def crew(self, tid: str, cid: str, raw: Dict[str, Any]) -> Optional[Crew]:
        """None when HR is not part of this installation, or has nobody in it."""
        staff = self._staff(tid, cid)
        if not staff:
            return None
        listed, needed = self._centre_rows(tid, cid)
        centres = []
        for wc_id, centre in raw["centres"].items():
            per_day, free = planner.centre_time(raw, wc_id)
            pace = to_decimal(centre["efficiency_pct"]) / 100
            if pace <= 0 or wc_id not in listed:
                continue
            centres.append(Centre(wc_id, centre["name"], needed.get(wc_id, 1), pace, lambda d, f=per_day, n=centre["units"] * pace: f(d) / n if n else Decimal(0), lambda d, a=per_day, b=free: a(d) - b(d), tuple(listed[wc_id])))
        used = {p for c in centres for p in c.people}
        people = [Person(e["id"], e["full_name"], e["designation"]) for e in staff.values() if e["id"] in used]
        times = self._times(tid, cid)
        return Crew(raw["today"], people, centres, lambda p, d: Decimal(times(p, d)[0]), self._given(tid, cid))

    def _times(self, tid: str, cid: str) -> Any:
        """Minutes and a word for one person and day, read from HR a month at a time."""
        hrms, months = self.services["hrms"], {}

        def at(person: str, day: str) -> Tuple[int, str]:
            key = (person, day[:7])
            if key not in months:
                first = dt.date.fromisoformat(f"{day[:7]}-01")
                last = (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
                months[key] = hrms.working_time(tid, cid, person, first.isoformat(), last.isoformat())
            return months[key].get(day, (0, ""))
        return at

    def people_board(self, tid: str, cid: str) -> Dict[str, Any]:
        """Who runs what, and how much time each of them has on the coming working days."""
        staff, (listed, needed) = self._staff(tid, cid), self._centre_rows(tid, cid)
        raw = self.mfg.planning_facts(tid, cid, [], 4, others_first=True)
        crew = self.crew(tid, cid, raw)
        past = self._has_worked(tid, cid, staff)
        centres = [{"id": wc, "name": c["name"], "machines": c["units"], "people": needed.get(wc, 1), "listed": [{"id": e, "name": staff[e]["full_name"]} for e in listed.get(wc, []) if e in staff],
                    "worked_before": [{"id": e, "name": staff[e]["full_name"], "hours": h} for e, h in past.get(wc, [])]} for wc, c in raw["centres"].items()]
        out: Dict[str, Any] = {"hr": bool(self.services.get("hrms")), "staff": [{"id": e["id"], "name": e["full_name"], "job": e["designation"], "department": e["department"]} for e in staff.values()], "centres": centres, "days": [], "board": []}
        if not crew or not crew.people:
            return out
        times, day = self._times(tid, cid), raw["today"]
        days = [(dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat() for n in range(BOARD_DAYS)]
        out["days"] = [d for d in days if raw["is_working"](d)][:6]
        running = self._running(tid, cid)
        for p in sorted(crew.people.values(), key=lambda p: p.name):
            cells = []
            for d in out["days"]:
                minutes, word = times(p.id, d)
                work = [g for g in crew.given if g.person == p.id and g.day == d]
                cells.append({"day": d, "at_work": minutes, "word": word, "free": float(crew.free(p.id, d)), "other": float(crew.other(p.id, d)), "named": float(sum((g.minutes for g in work), Decimal(0))), "on": sorted({g.what for g in work})})
            out["board"].append({"id": p.id, "name": p.name, "job": p.job, "runs": [c.name for c in crew.centres.values() if p.id in c.people], "now": running.get(p.id, ""), "days": cells})
        return out

    def _running(self, tid: str, cid: str) -> Dict[str, str]:
        """Who has a job running on the shop floor at this moment, by login or by the name they entered."""
        staff = self._staff(tid, cid)
        users = {r["user_id"]: r["id"] for r in self._rows("hrms_employees", tid, company_id=cid, status="active") if r["user_id"]} if staff else {}
        names = {e["full_name"].strip().lower(): e["id"] for e in staff.values()}
        out = {}
        for row in self.db.fetchall("SELECT j.operator_id, j.operator_name, j.name, o.wo_no FROM mfg_job_cards j JOIN mfg_work_orders o ON o.id = j.wo_id WHERE j.tenant_id = ? AND j.company_id = ? AND j.status = 'running'", (tid, cid)):
            who = names.get(row["operator_name"].strip().lower()) or users.get(row["operator_id"])
            if who:
                out[who] = f"{row['name']} on {row['wo_no']}"
        return out

    def _has_worked(self, tid: str, cid: str, staff: Dict[str, Dict[str, Any]]) -> Dict[str, List[Tuple[str, int]]]:
        """Who has run each work centre before, from the time booked on jobs. It is offered, never used without a person's word."""
        names: Dict[str, str] = {}
        for e in staff.values():
            for name in (e["full_name"], e["full_name"].split()[0] if sum(x["full_name"].split()[0] == e["full_name"].split()[0] for x in staff.values()) == 1 else ""):
                if name:
                    names[name.strip().lower()] = e["id"]
        hours: Dict[str, Dict[str, Decimal]] = {}
        for row in self.db.fetchall("SELECT work_center_id, operator_name, minutes FROM mfg_time_logs WHERE tenant_id = ? AND ended_at IS NOT NULL", (tid,)):
            who = names.get(row["operator_name"].strip().lower())
            if who and row["work_center_id"]:
                centre = hours.setdefault(row["work_center_id"], {})
                centre[who] = centre.get(who, Decimal(0)) + to_decimal(row["minutes"]) / 60
        return {wc: [(e, int(h)) for e, h in sorted(found.items(), key=lambda x: (-x[1], x[0])) if h >= 1] for wc, found in hours.items()}

    def set_crew(self, tid: str, cid: str, centre_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        chosen = data.get("employee_ids")
        if not isinstance(chosen, list):
            raise ValueError("Choose the people")
        try:
            needed = int(data.get("people") or 1)
        except (TypeError, ValueError):
            raise ValueError("Enter how many people one machine needs") from None
        if not 1 <= needed <= 50:
            raise ValueError("One machine needs from 1 to 50 people")
        staff = self._staff(tid, cid)
        if any(e not in staff for e in chosen):
            raise KeyError("Employee not found")
        if chosen and len(set(chosen)) < needed:
            raise ValueError(f"One machine needs {needed} people, so choose at least {needed}")
        with self.db.transaction(tid):
            if not self.db.fetchone("SELECT id FROM mfg_work_centers WHERE tenant_id = ? AND company_id = ? AND id = ?", (tid, cid, centre_id)):
                raise KeyError("Work centre not found")
            self.db.execute("DELETE FROM poa_crew WHERE tenant_id = ? AND work_center_id = ?", (tid, centre_id))
            self.db.execute("DELETE FROM poa_centres WHERE tenant_id = ? AND work_center_id = ?", (tid, centre_id))
            for e in dict.fromkeys(chosen):
                self._insert("poa_crew", {"id": new_id("pac"), "tenant_id": tid, "company_id": cid, "work_center_id": centre_id, "employee_id": e})
            self._insert("poa_centres", {"id": new_id("pan"), "tenant_id": tid, "company_id": cid, "work_center_id": centre_id, "people": needed, "updated_by": actor, "updated_at": utc_now_iso()})
            self._log(tid, actor, "crew_changed", "mfg_work_center", centre_id, {"people": len(set(chosen)), "needed": needed})
        return self.people_board(tid, cid)

    # ── For one order ─────────────────────────────────────────────────────
    def leave_near(self, tid: str, cid: str, plan: Dict[str, Any]) -> List[str]:
        """Undecided leave of people who were given work on those days."""
        out = []
        people = plan.get("people") or {}
        days: Dict[str, set] = {}
        names: Dict[str, str] = {}
        for work in people.get("work", []):
            for d in work["days"]:
                days.setdefault(d["person"], set()).add(d["day"])
            names.update({w["id"]: w["name"] for w in work["who"]})
        if days:
            for asked in self.services["hrms"].leave_asked_for(tid, cid, people["from"], people["to"]):
                hit = sorted(d for d in days.get(asked["employee_id"], ()) if asked["from_date"] <= d <= asked["to_date"])
                if hit:
                    out.append(f"{names[asked['employee_id']]} has work here on {planner.long_date(hit[0])}, and has asked for leave that is not decided yet")
        return out

    def put_names(self, tid: str, cid: str, order_id: str, job: Dict[str, Any], made: Dict[str, Any], plan: Dict[str, Any]) -> None:
        """Write the people of the plan on the job cards of a work order."""
        cards = sorted(made["job_cards"], key=lambda c: c["seq"])
        for work in (plan.get("people") or {}).get("work", []):
            if work["item_id"] != job["item_id"] or not work["who"]:
                continue
            card = cards[work["step"]]
            for d in work["days"]:
                self._insert("poa_work", {"id": new_id("paw"), "tenant_id": tid, "company_id": cid, "order_id": order_id, "job_card_id": card["id"], "work_center_id": card["work_center_id"], "employee_id": d["person"], "work_date": d["day"], "minutes": str(d["minutes"])})
            self.mfg.name_operator(tid, cid, card["id"], ", ".join(w["name"] for w in work["who"]))

    def who_works(self, tid: str, cid: str, order_id: str) -> List[Dict[str, Any]]:
        """The people on a set-up order as it stands now, with a warning when one of them won't be in."""
        rows = self.db.fetchall(
            "SELECT w.*, j.name AS step, j.status, o.wo_no, i.name AS item FROM poa_work w JOIN mfg_job_cards j ON j.id = w.job_card_id JOIN mfg_work_orders o ON o.id = j.wo_id JOIN inv_items i ON i.id = o.item_id "
            "WHERE w.tenant_id = ? AND w.order_id = ? ORDER BY w.work_date, w.id", (tid, order_id))
        if not rows or not self.services.get("hrms"):
            return []
        names = {e["id"]: e for e in self.services["hrms"].list_employees(tid, cid)}
        times, today = self._times(tid, cid), today_iso()
        out: Dict[Any, Dict[str, Any]] = {}
        for r in rows:
            person = names.get(r["employee_id"], {"full_name": "Someone who left", "status": "exited"})
            entry = out.setdefault((r["job_card_id"], r["employee_id"]), {"job_card_id": r["job_card_id"], "employee_id": r["employee_id"], "name": person["full_name"], "step": r["step"], "wo_no": r["wo_no"], "item": r["item"], "status": r["status"], "from": r["work_date"], "to": r["work_date"], "minutes": 0.0, "warn": ""})
            entry["to"] = r["work_date"]
            entry["minutes"] += float(r["minutes"])
            if r["status"] in ("pending", "paused", "running") and r["work_date"] >= today and not entry["warn"]:
                minutes = times(r["employee_id"], r["work_date"])[0] if person["status"] == "active" else 0
                if minutes < float(r["minutes"]) - 1:
                    entry["warn"] = f"Not in for it on {planner.long_date(r['work_date'])}"
        return list(out.values())

    def stand_ins(self, tid: str, cid: str, order_id: str, job_card_id: str, employee_id: str) -> List[Dict[str, Any]]:
        """Who else can run that machine, and how much of the work still to come they have time for."""
        rows = [r for r in self._rows("poa_work", tid, "work_date", order_id=order_id, job_card_id=job_card_id, employee_id=employee_id) if r["work_date"] >= today_iso()]
        if not rows:
            raise ValueError("There is no work to come on this step")
        raw = self.mfg.planning_facts(tid, cid, [], others_first=True)
        crew = self.crew(tid, cid, raw)
        centre = crew.centres.get(rows[0]["work_center_id"]) if crew else None
        need = sum(float(r["minutes"]) for r in rows)
        on_it = {r["employee_id"] for r in self._rows("poa_work", tid, job_card_id=job_card_id)}
        out = []
        for p in centre.people if centre and crew else ():
            if p != employee_id:
                # The shared other work is a guess, so only real absence and named work count here.
                can = sum(min(float(r["minutes"]), float(max(Decimal(0), crew.at_work(p, r["work_date"]) - crew.named(p, r["work_date"])))) for r in rows)
                out.append({"id": p, "name": crew.people[p].name, "need": need, "can": can, "on_it": p in on_it})
        return sorted(out, key=lambda x: (-x["can"], x["name"]))

    def hand_over(self, tid: str, cid: str, order_id: str, data: Dict[str, Any], actor: str) -> None:
        """Give what one person still has to do on a step to someone else."""
        card, old, new = (str(data.get(k) or "") for k in ("job_card_id", "employee_id", "to"))
        with self.db.transaction(tid):
            self.db.lock_row("poa_orders", tid, order_id)
            other = next((x for x in self.stand_ins(tid, cid, order_id, card, old) if x["id"] == new), None)
            if not other:
                raise ValueError("Choose someone who can run this machine")
            if other["can"] + 1 < other["need"]:
                raise ValueError(f"{other['name']} has time for {planner.clock(Decimal(str(other['can'])))} of the {planner.clock(Decimal(str(other['need'])))} on those days")
            self.db.execute("UPDATE poa_work SET employee_id = ? WHERE tenant_id = ? AND order_id = ? AND job_card_id = ? AND employee_id = ? AND work_date >= ?", (new, tid, order_id, card, old, today_iso()))
            staff = {e["id"]: e["full_name"] for e in self.services["hrms"].list_employees(tid, cid)}
            left = dict.fromkeys(r["employee_id"] for r in self._rows("poa_work", tid, "work_date", job_card_id=card))
            self.mfg.name_operator(tid, cid, card, ", ".join(staff.get(e, "") for e in left))
            self._log(tid, actor, "work_handed_over", "mfg_job_card", card, {"from": old, "to": new})
            self._tell_handed_over(tid, cid, self._order(tid, cid, order_id), old, new, card, actor)
