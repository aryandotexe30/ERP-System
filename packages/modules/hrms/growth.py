from __future__ import annotations

from typing import Any, Dict, List, Optional

from packages.modules.hrms.common import ZERO, HRBase, choice, iso_date, new_id, next_month, month_range, number, required, text, to_decimal, utc_now_iso


class GrowthMixin(HRBase):
    """Appraisals built on goals with a target (KPIs, or key results under an objective), and training."""

    # ── Review rounds ──────────────────────────────────────────────────────
    def start_cycle(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Open a round of reviews. Each person's manager is their reviewer, and HR reviews those without one."""
        required(data, name="Name", from_date="From", to_date="To")
        start, end = iso_date(data["from_date"], "From"), iso_date(data["to_date"], "To")
        if end <= start:
            raise ValueError("The end must be after the start")
        with self.db.transaction(tid):
            people = [e for e in self._rows("hrms_employees", tid, "full_name", company_id=cid, status="active") if e["joined_on"] <= end]
            if not people:
                raise ValueError("Add people first")
            cycle_id, now = new_id("cyc"), utc_now_iso()
            self._insert("hrms_review_cycles", {"id": cycle_id, "tenant_id": tid, "company_id": cid, "name": text(data["name"]), "from_date": start, "to_date": end, "created_by": actor, "created_at": now})
            for e in people:
                self._insert("hrms_reviews", {"id": new_id("rev"), "tenant_id": tid, "company_id": cid, "cycle_id": cycle_id, "employee_id": e["id"], "reviewer_id": e["manager_id"], "updated_at": now})
                self._notify(tid, e["user_id"], "Goals to set", f"{text(data['name'])} has started. Agree your goals with your manager.")
            self._log(tid, actor, "review_round.started", "hrms_review_cycle", cycle_id, {"people": len(people)})
        return {"id": cycle_id}

    def close_cycle(self, tid: str, cid: str, cycle_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._get("hrms_review_cycles", tid, cycle_id, "Review round", cid)
            self._update("hrms_review_cycles", tid, cycle_id, {"status": "closed"})
            self._log(tid, actor, "review_round.closed", "hrms_review_cycle", cycle_id)
        return {"status": "closed"}

    def list_cycles(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        reviews = self._review_rows(tid, company_id=cid)
        return [{**{k: c[k] for k in ("id", "name", "from_date", "to_date", "status")}, "reviews": [r for r in reviews if r["cycle_id"] == c["id"]]} for c in self._rows("hrms_review_cycles", tid, "created_at DESC", company_id=cid)]

    def _review_rows(self, tid: str, **where: Any) -> List[Dict[str, Any]]:
        out = []
        for r in self._rows("hrms_reviews", tid, "updated_at DESC", **where):
            e, cycle = self._employee(tid, r["employee_id"]), self._get("hrms_review_cycles", tid, r["cycle_id"], "Review round")
            out.append({"id": r["id"], "cycle_id": r["cycle_id"], "cycle": cycle["name"], "round_open": cycle["status"] == "open", "employee_id": e["id"], "full_name": e["full_name"], "designation": e["designation"], "reviewer_id": r["reviewer_id"],
                        "reviewer": self._employee(tid, r["reviewer_id"])["full_name"] if r["reviewer_id"] else "HR", "status": r["status"], "rating": float(r["rating"]) if r["rating"] else None})
        return sorted(out, key=lambda r: r["full_name"])

    def _review(self, tid: str, cid: str, review_id: str, me: Optional[str]) -> Dict[str, Any]:
        """The review, when this person may see it. me is None for HR."""
        r = self._get("hrms_reviews", tid, review_id, "Review", cid)
        if me is not None and me not in (r["employee_id"], r["reviewer_id"]):
            raise KeyError("Review not found")
        return r

    def get_review(self, tid: str, cid: str, review_id: str, me: Optional[str] = None) -> Dict[str, Any]:
        r = self._review(tid, cid, review_id, me)
        hidden = me == r["employee_id"] and r["status"] != "done"  # the manager's view is shown once it is final
        goals = []
        for g in self._rows("hrms_goals", tid, "position", review_id=review_id):
            target, achieved = to_decimal(g["target"]), to_decimal(g["achieved"])
            goals.append({**{k: g[k] for k in ("id", "objective", "measure", "unit", "own_rating")}, "target": float(target), "achieved": float(achieved), "weight": float(g["weight"]), "progress": float(round(achieved / target * 100, 1)) if target else 0,
                          "rating": None if hidden else g["rating"], "note": "" if hidden else g["note"]})
        row = self._review_rows(tid, id=review_id)[0]
        return {**row, "rating": None if hidden else row["rating"], "own_comment": r["own_comment"], "comment": "" if hidden else r["comment"], "goals": goals, "mine": me is not None and me == r["employee_id"]}

    def list_own_reviews(self, tid: str, employee_id: str) -> Dict[str, Any]:
        own = self._review_rows(tid, employee_id=employee_id)
        return {"mine": [{**r, "rating": r["rating"] if r["status"] == "done" else None} for r in own], "team": [r for r in self._review_rows(tid, reviewer_id=employee_id) if r["round_open"]]}

    def _open_review(self, tid: str, cid: str, review_id: str, me: Optional[str], *statuses: str) -> Dict[str, Any]:
        r = self._review(tid, cid, review_id, me)
        if self._get("hrms_review_cycles", tid, r["cycle_id"], "Review round")["status"] != "open":
            raise ValueError("This review round is closed")
        if r["status"] not in statuses:
            raise ValueError("This step is already done")
        return r

    def set_goals(self, tid: str, cid: str, review_id: str, data: Dict[str, Any], actor: str, me: Optional[str] = None) -> Dict[str, Any]:
        """Replace the goals. Either side may write them, and the manager or HR agrees them."""
        rows = []
        for g in data.get("goals") or []:
            required(g, measure="Goal", target="Target", weight="Weight")
            rows.append({"objective": text(g.get("objective")), "measure": text(g["measure"]), "target": number(g["target"], "Target", 0, exclusive=True), "unit": text(g.get("unit")), "weight": number(g["weight"], "Weight", 0, exclusive=True, maximum=100)})
        if sum((g["weight"] for g in rows), ZERO) != 100:
            raise ValueError(f"The weights must add up to 100. They add up to {sum((g['weight'] for g in rows), ZERO):g}")
        with self.db.transaction(tid):
            r = self._open_review(tid, cid, review_id, me, "goals", "active")
            own = me == r["employee_id"]
            if own and r["status"] == "active":
                raise ValueError("These goals are agreed. Ask your manager to change them")
            old = {g["measure"]: g["achieved"] for g in self._rows("hrms_goals", tid, review_id=review_id)}
            self.db.execute("DELETE FROM hrms_goals WHERE tenant_id = ? AND review_id = ?", (tid, review_id))
            for n, g in enumerate(rows):
                self._insert("hrms_goals", {"id": new_id("gol"), "tenant_id": tid, "company_id": cid, "review_id": review_id, "position": n, **g, "achieved": old.get(g["measure"], "0")})
            self._update("hrms_reviews", tid, review_id, {"status": "goals" if own else "active", "updated_at": utc_now_iso()})
            self._log(tid, actor, "review.goals_set", "hrms_review", review_id, {"goals": len(rows)})
        return self.get_review(tid, cid, review_id, me)

    def _rate(self, tid: str, review_id: str, data: Dict[str, Any], column: str) -> None:
        given = {str(g.get("id")): g for g in data.get("goals") or []}
        for g in self._rows("hrms_goals", tid, review_id=review_id):
            d = given.get(g["id"], {})
            if not d.get(column):
                raise ValueError("Give every goal a rating")
            values: Dict[str, Any] = {column: int(number(d[column], "Rating", 1, maximum=5))}
            if d.get("achieved") not in (None, ""):
                values["achieved"] = number(d["achieved"], "Achieved")
            if column == "rating":
                values["note"] = text(d.get("note"))
            self._update("hrms_goals", tid, g["id"], values)

    def update_progress(self, tid: str, cid: str, review_id: str, data: Dict[str, Any], actor: str, me: Optional[str] = None) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._open_review(tid, cid, review_id, me, "active")
            known = {g["id"] for g in self._rows("hrms_goals", tid, review_id=review_id)}
            for g in data.get("goals") or []:
                if g.get("id") in known:
                    self._update("hrms_goals", tid, g["id"], {"achieved": number(g.get("achieved") or 0, "Achieved")})
            self._update("hrms_reviews", tid, review_id, {"updated_at": utc_now_iso()})
        return self.get_review(tid, cid, review_id, me)

    def submit_own_review(self, tid: str, cid: str, review_id: str, data: Dict[str, Any], actor: str, me: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            r = self._open_review(tid, cid, review_id, me, "active")
            if r["employee_id"] != me:
                raise PermissionError("Only the person can write their own review")
            self._rate(tid, review_id, data, "own_rating")
            self._update("hrms_reviews", tid, review_id, {"own_comment": text(data.get("comment")), "status": "submitted", "updated_at": utc_now_iso()})
            if r["reviewer_id"]:
                self._notify(tid, self._employee(tid, r["reviewer_id"])["user_id"], "Review to finish", f"{self._employee(tid, me)['full_name']} finished their own review.")
        return self.get_review(tid, cid, review_id, me)

    def finish_review(self, tid: str, cid: str, review_id: str, data: Dict[str, Any], actor: str, me: Optional[str] = None) -> Dict[str, Any]:
        """The reviewer's ratings. The result is the average of the goals by weight, from 1 to 5."""
        with self.db.transaction(tid):
            r = self._open_review(tid, cid, review_id, me, "active", "submitted")
            e = self._employee(tid, r["employee_id"])
            if me is not None and r["reviewer_id"] != me:
                raise PermissionError("Your manager finishes the review")
            self._refuse_own(e, actor)
            self._rate(tid, review_id, data, "rating")
            goals = self._rows("hrms_goals", tid, review_id=review_id)
            rating = sum((to_decimal(g["weight"]) * g["rating"] for g in goals), ZERO) / 100
            self._update("hrms_reviews", tid, review_id, {"comment": text(data.get("comment")), "rating": round(rating, 2), "status": "done", "updated_at": utc_now_iso()})
            self._notify(tid, e["user_id"], "Your review is ready", "You can read it in My HR.")
            self._log(tid, actor, "review.finished", "hrms_review", review_id)
        return self.get_review(tid, cid, review_id, me)

    def reopen_review(self, tid: str, cid: str, review_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._open_review(tid, cid, review_id, None, "done", "submitted")
            self._update("hrms_reviews", tid, review_id, {"status": "active", "rating": None, "updated_at": utc_now_iso()})
            self._log(tid, actor, "review.reopened", "hrms_review", review_id)
        return self.get_review(tid, cid, review_id)

    # ── Training ───────────────────────────────────────────────────────────
    def list_courses(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        names = {e["id"]: e["full_name"] for e in self._rows("hrms_employees", tid, company_id=cid)}
        people: Dict[str, List[Dict[str, Any]]] = {}
        for p in self._rows("hrms_course_people", tid, company_id=cid):
            people.setdefault(p["course_id"], []).append({"employee_id": p["employee_id"], "full_name": names[p["employee_id"]], "status": p["status"], "score": p["score"], "expires_on": p["expires_on"]})
        return [{**{k: c[k] for k in ("id", "title", "trainer", "held_on", "place", "valid_months", "note", "status")}, "hours": float(c["hours"]), "people": sorted(people.get(c["id"], []), key=lambda p: p["full_name"])}
                for c in self._rows("hrms_courses", tid, "held_on DESC", company_id=cid)]

    def save_course(self, tid: str, cid: str, data: Dict[str, Any], actor: str, course_id: Optional[str] = None) -> Dict[str, Any]:
        required(data, title="Training", held_on="Date")
        values = {**{k: text(data.get(k)) for k in ("title", "trainer", "place", "note")}, "held_on": iso_date(data["held_on"], "Date"), "hours": number(data.get("hours") or 0, "Hours", maximum=1000), "valid_months": int(number(data.get("valid_months") or 0, "Valid for", maximum=120))}
        with self.db.transaction(tid):
            if course_id:
                if self._get("hrms_courses", tid, course_id, "Training", cid)["status"] == "done":
                    raise ValueError("Attendance for this training is already recorded")
                self._update("hrms_courses", tid, course_id, values)
            else:
                course_id = new_id("crs")
                self._insert("hrms_courses", {"id": course_id, "tenant_id": tid, "company_id": cid, **values, "created_at": utc_now_iso()})
            if "employee_ids" in data:
                self.db.execute("DELETE FROM hrms_course_people WHERE tenant_id = ? AND course_id = ?", (tid, course_id))
                for employee_id in dict.fromkeys(data["employee_ids"]):
                    e = self._employee(tid, employee_id, cid)
                    self._insert("hrms_course_people", {"id": new_id("cpl"), "tenant_id": tid, "company_id": cid, "course_id": course_id, "employee_id": e["id"]})
                    self._notify(tid, e["user_id"], "Training planned", f"{values['title']} is on {values['held_on']}.")
            self._log(tid, actor, "training.saved", "hrms_course", course_id)
        return {"id": course_id}

    def record_course(self, tid: str, cid: str, course_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Who came, with an optional score. A certificate that runs out gets its end date."""
        if data.get("cancel"):
            state = "cancelled"
        else:
            state = "done"
        with self.db.transaction(tid):
            c = self._get("hrms_courses", tid, course_id, "Training", cid)
            if c["status"] != "planned":
                raise ValueError("This training is already closed")
            if state == "done":
                if c["held_on"] > self.today(tid, cid).isoformat():
                    raise ValueError("This training has not been held yet")
                ends = None
                if c["valid_months"]:
                    ends = f"{next_month(c['held_on'][:7], c['valid_months'])}-{c['held_on'][8:]}"
                    ends = min(ends, month_range(ends[:7])[1].isoformat())
                came = {str(p.get("employee_id")): p for p in data.get("people") or []}
                for p in self._rows("hrms_course_people", tid, course_id=course_id):
                    d = came.get(p["employee_id"], {})
                    here = choice(d.get("status") or "absent", "Attendance", ("attended", "absent")) == "attended"
                    self._update("hrms_course_people", tid, p["id"], {"status": "attended" if here else "absent", "score": text(d.get("score")), "expires_on": ends if here else None})
            self._update("hrms_courses", tid, course_id, {"status": state})
            self._log(tid, actor, f"training.{state}", "hrms_course", course_id)
        return {"status": state}

    def trainings_of(self, tid: str, employee_id: str) -> List[Dict[str, Any]]:
        out = []
        for p in self._rows("hrms_course_people", tid, employee_id=employee_id):
            c = self._get("hrms_courses", tid, p["course_id"], "Training")
            if c["status"] != "cancelled":
                out.append({"id": p["id"], "title": c["title"], "trainer": c["trainer"], "held_on": c["held_on"], "place": c["place"], "status": p["status"], "score": p["score"], "expires_on": p["expires_on"]})
        return sorted(out, key=lambda c: c["held_on"], reverse=True)

    def _running_out(self, tid: str, cid: str, until: str) -> List[Dict[str, Any]]:
        """Certificates that end by a date, unless a newer one for the same training is held."""
        rows = self.db.fetchall("SELECT p.employee_id, p.expires_on, c.title FROM hrms_course_people p JOIN hrms_courses c ON c.id = p.course_id AND c.tenant_id = p.tenant_id "
                                "WHERE p.tenant_id = ? AND p.company_id = ? AND p.expires_on IS NOT NULL ORDER BY p.expires_on", (tid, cid))
        latest = {(r["employee_id"], r["title"]): r for r in rows}
        return [r for r in latest.values() if r["expires_on"] <= until]
