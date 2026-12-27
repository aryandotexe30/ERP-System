from __future__ import annotations

import datetime as dt
import json
from typing import Any, Dict, List, Optional

from packages.modules.hrms.common import choice, decode_file, iso_date, new_id, number, optional_date, required, text, to_decimal, utc_now_iso
from packages.modules.hrms.payroll import PayrollMixin
from packages.modules.hrms.records import RecordsMixin

STAGES = ("applied", "shortlisted", "interview", "offer", "hired", "rejected")
SOURCES = ("", "referral", "job_site", "newspaper", "agency", "walk_in", "campus", "other")


class HiringMixin(PayrollMixin, RecordsMixin):
    """Requests to hire, candidates, interviews and offers. Hiring someone creates the employee."""

    # ── Positions ──────────────────────────────────────────────────────────
    def list_jobs(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        departments = {d["id"]: d["name"] for d in self._rows("hrms_departments", tid, company_id=cid)}
        stages: Dict[str, List[str]] = {}
        for c in self._rows("hrms_candidates", tid, company_id=cid):
            stages.setdefault(c["job_id"], []).append(c["stage"])
        return [{**j, "department": departments.get(j["department_id"], ""), "requested_by_name": self._user_name(tid, j["requested_by"]), "hired": stages.get(j["id"], []).count("hired"),
                 "candidates": sum(1 for s in stages.get(j["id"], []) if s not in ("hired", "rejected"))} for j in self._rows("hrms_jobs", tid, "created_at DESC", company_id=cid)]

    def save_job(self, tid: str, cid: str, data: Dict[str, Any], actor: str, job_id: Optional[str] = None) -> Dict[str, Any]:
        required(data, title="Position", openings="How many")
        values = {
            "title": text(data["title"]), "department_id": self._get("hrms_departments", tid, data["department_id"], "Department", cid)["id"] if data.get("department_id") else None,
            "openings": int(number(data["openings"], "How many", 1, maximum=1000)), "needed_by": optional_date(data.get("needed_by"), "Needed by"), "reason": text(data.get("reason")), "description": text(data.get("description"))}
        with self.db.transaction(tid):
            if job_id:
                self._get("hrms_jobs", tid, job_id, "Position", cid)
                self._update("hrms_jobs", tid, job_id, values)
            else:
                job_id = new_id("job")
                self._insert("hrms_jobs", {"id": job_id, "tenant_id": tid, "company_id": cid, "job_no": self.numbering.next_number(tid, cid, "JOB", prefix="JOB-"), **values, "requested_by": actor, "created_at": utc_now_iso()})
            self._log(tid, actor, "job.saved", "hrms_job", job_id, {"title": values["title"]})
        return {"id": job_id}

    def decide_job(self, tid: str, cid: str, job_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        decision = choice(data.get("decision"), "Decision", ("approved", "rejected", "closed"))
        with self.db.transaction(tid):
            job = self._get("hrms_jobs", tid, job_id, "Position", cid)
            if (job["status"] == "requested") != (decision != "closed") or job["status"] in ("closed", "rejected"):
                raise ValueError("This has already been decided")
            self._update("hrms_jobs", tid, job_id, {"status": {"approved": "open"}.get(decision, decision), "decided_by": actor, "decision_note": text(data.get("note"))})
            self._log(tid, actor, f"job.{decision}", "hrms_job", job_id)
            if decision != "closed" and job["requested_by"] != actor:
                self._notify(tid, job["requested_by"], f"Position {decision}", f"{job['title']} was {decision}.")
        return {"status": "saved"}

    # ── Candidates ─────────────────────────────────────────────────────────
    def list_candidates(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        jobs = {j["id"]: j["title"] for j in self._rows("hrms_jobs", tid, company_id=cid)}
        ratings: Dict[str, List[int]] = {}
        for i in self._rows("hrms_interviews", tid, company_id=cid, status="done"):
            ratings.setdefault(i["candidate_id"], []).append(i["rating"])
        return [{**{k: c[k] for k in ("id", "job_id", "full_name", "phone", "email", "source", "stage", "created_at", "employee_id")}, "job": jobs[c["job_id"]], "experience_years": float(c["experience_years"]),
                 "rating": round(sum(ratings[c["id"]]) / len(ratings[c["id"]]), 1) if c["id"] in ratings else None} for c in self._rows("hrms_candidates", tid, "created_at DESC", company_id=cid)]

    def get_candidate(self, tid: str, cid: str, candidate_id: str, with_pay: bool = False) -> Dict[str, Any]:
        c = self._get("hrms_candidates", tid, candidate_id, "Candidate", cid)
        return {
            **{k: v for k, v in c.items() if k not in ("tenant_id", "company_id", "file_key", "expected_ctc")}, "has_file": bool(c["file_key"]), "experience_years": float(c["experience_years"]),
            "job": self._get("hrms_jobs", tid, c["job_id"], "Position")["title"], "interviews": self._interviews(tid, candidate_id=candidate_id),
            "offers": [self._offer_view(tid, cid, o, with_pay) for o in self._rows("hrms_offers", tid, "created_at DESC", candidate_id=candidate_id)], **({"expected_ctc": float(c["expected_ctc"])} if with_pay else {})}

    def save_candidate(self, tid: str, cid: str, data: Dict[str, Any], actor: str, candidate_id: Optional[str] = None) -> Dict[str, Any]:
        required(data, full_name="Name", job_id="Position")
        file = decode_file(data["file"]) if data.get("file") else None
        values: Dict[str, Any] = {k: text(data.get(k)) for k in ("full_name", "phone", "email", "current_employer", "note")}
        values.update(source=choice(text(data.get("source")), "Source", SOURCES), experience_years=number(data.get("experience_years") or 0, "Experience", maximum=60), notice_days=int(number(data.get("notice_days") or 0, "Notice", maximum=365)), updated_at=utc_now_iso())
        if "expected_ctc" in data:
            values["expected_ctc"] = number(data["expected_ctc"] or 0, "Expected pay")
        with self.db.transaction(tid):
            job = self._get("hrms_jobs", tid, data["job_id"], "Position", cid)
            if candidate_id:
                self._get("hrms_candidates", tid, candidate_id, "Candidate", cid)
            else:
                if job["status"] != "open":
                    raise ValueError("This position is not open. Approve it first")
                candidate_id = new_id("cnd")
                self._insert("hrms_candidates", {"id": candidate_id, "tenant_id": tid, "company_id": cid, "job_id": job["id"], "full_name": values["full_name"], "created_at": utc_now_iso(), "updated_at": utc_now_iso()})
            if file:
                values.update(file_key=f"hrms/candidates/{candidate_id}", file_name=file[1], file_type=file[2])
                self.storage.put(tid, values["file_key"], file[0], file[2])
            self._update("hrms_candidates", tid, candidate_id, values)
            self._log(tid, actor, "candidate.saved", "hrms_candidate", candidate_id)
        return {"id": candidate_id}

    def move_candidate(self, tid: str, cid: str, candidate_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        stage = choice(data.get("stage"), "Stage", ("applied", "shortlisted", "interview", "rejected"))
        with self.db.transaction(tid):
            c = self._get("hrms_candidates", tid, candidate_id, "Candidate", cid)
            if c["stage"] == "hired":
                raise ValueError("This person has already been hired")
            offers = [o for o in self._rows("hrms_offers", tid, candidate_id=candidate_id) if o["status"] in ("sent", "accepted")]
            for o in offers:
                self._update("hrms_offers", tid, o["id"], {"status": "withdrawn"})
            self._update("hrms_candidates", tid, candidate_id, {"stage": stage, "updated_at": utc_now_iso(), **({"note": text(data["note"])} if data.get("note") else {})})
            self._log(tid, actor, "candidate.moved", "hrms_candidate", candidate_id, {"stage": stage})
        return {"status": "saved"}

    def candidate_file(self, tid: str, cid: str, candidate_id: str, interviewer_id: Optional[str] = None) -> Dict[str, Any]:
        if interviewer_id and not self._rows("hrms_interviews", tid, candidate_id=candidate_id, interviewer_id=interviewer_id):
            raise KeyError("Candidate not found")
        return self._stored(tid, self._get("hrms_candidates", tid, candidate_id, "Candidate", cid))

    # ── Interviews ─────────────────────────────────────────────────────────
    def _interviews(self, tid: str, **where: Any) -> List[Dict[str, Any]]:
        out = []
        for i in self._rows("hrms_interviews", tid, "starts_at DESC", **where):
            c = self._get("hrms_candidates", tid, i["candidate_id"], "Candidate")
            out.append({**{k: i[k] for k in ("id", "candidate_id", "interviewer_id", "starts_at", "place", "status", "rating", "recommend", "feedback")}, "interviewer": self._employee(tid, i["interviewer_id"])["full_name"],
                        "candidate": c["full_name"], "job": self._get("hrms_jobs", tid, c["job_id"], "Position")["title"], "has_file": bool(c["file_key"])})
        return out

    def plan_interview(self, tid: str, cid: str, candidate_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, interviewer_id="Interviewer", date="Date", time="Time")
        try:
            starts = dt.datetime.fromisoformat(f"{data['date']}T{data['time']}").strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            raise ValueError("Enter a date and a time") from None
        with self.db.transaction(tid):
            c = self._get("hrms_candidates", tid, candidate_id, "Candidate", cid)
            if c["stage"] in ("hired", "rejected"):
                raise ValueError("This application is closed")
            who = self._employee(tid, data["interviewer_id"], cid)
            row_id = new_id("ivw")
            self._insert("hrms_interviews", {"id": row_id, "tenant_id": tid, "company_id": cid, "candidate_id": candidate_id, "interviewer_id": who["id"], "starts_at": starts, "place": text(data.get("place")), "created_at": utc_now_iso()})
            if c["stage"] in ("applied", "shortlisted"):
                self._update("hrms_candidates", tid, candidate_id, {"stage": "interview", "updated_at": utc_now_iso()})
            self._notify(tid, who["user_id"], "Interview planned", f"You interview {c['full_name']} on {starts.replace('T', ' at ')}.")
            self._log(tid, actor, "interview.planned", "hrms_candidate", candidate_id)
        return {"id": row_id}

    def finish_interview(self, tid: str, cid: str, row_id: str, data: Dict[str, Any], actor: str, interviewer_id: Optional[str] = None) -> Dict[str, Any]:
        """Record what the interviewer thought, or cancel the interview."""
        with self.db.transaction(tid):
            i = self._get("hrms_interviews", tid, row_id, "Interview", cid)
            if interviewer_id and i["interviewer_id"] != interviewer_id:
                raise KeyError("Interview not found")
            if i["status"] != "planned":
                raise ValueError("This interview is already closed")
            if data.get("cancel"):
                values: Dict[str, Any] = {"status": "cancelled"}
            else:
                required(data, rating="Rating", recommend="Would you hire", feedback="What you saw")
                values = {"status": "done", "rating": int(number(data["rating"], "Rating", 1, maximum=5)), "recommend": choice(data["recommend"], "Would you hire", ("yes", "maybe", "no")), "feedback": text(data["feedback"])}
            self._update("hrms_interviews", tid, row_id, values)
            self._log(tid, actor, f"interview.{values['status']}", "hrms_candidate", i["candidate_id"])
        return {"status": values["status"]}

    # ── Offers ─────────────────────────────────────────────────────────────
    def _offer_salary(self, tid: str, cid: str, data: Dict[str, Any]) -> Dict[str, Any]:
        joining = iso_date(data.get("joining_on"), "Joining date")
        someone = {"id": "", "tenant_id": tid, "company_id": cid, "joined_on": joining, "exit_date": None, "date_of_birth": None, "gender": "", "work_state": (self.tenancy.get_company(tid, cid) or {}).get("state_code", ""), "employment_type": "permanent"}
        return self._preview(tid, cid, someone, self._profile(tid, ""), {"structure_id": data.get("structure_id"), "amount": data.get("annual_ctc"), "basis": "ctc", "effective_from": joining})

    def make_offer(self, tid: str, cid: str, candidate_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, designation="Job title", joining_on="Joining date", valid_until="Valid until", annual_ctc="Yearly pay", structure_id="Pay structure")
        with self.db.transaction(tid):
            c = self._get("hrms_candidates", tid, candidate_id, "Candidate", cid)
            if c["stage"] in ("hired", "rejected"):
                raise ValueError("This application is closed")
            salary = self._offer_salary(tid, cid, data)
            for o in self._rows("hrms_offers", tid, candidate_id=candidate_id):
                if o["status"] in ("sent", "accepted"):
                    self._update("hrms_offers", tid, o["id"], {"status": "withdrawn"})
            offer_id = new_id("ofr")
            self._insert("hrms_offers", {
                "id": offer_id, "tenant_id": tid, "company_id": cid, "offer_no": self.numbering.next_number(tid, cid, "OFFER"), "candidate_id": candidate_id, "designation": text(data["designation"]), "joining_on": salary["effective_from"],
                "valid_until": iso_date(data["valid_until"], "Valid until"), "structure_id": data["structure_id"], "annual_ctc": to_decimal(salary["annual_ctc"]), "salary_json": salary, "terms": text(data.get("terms")), "created_by": actor, "created_at": utc_now_iso()})
            self._update("hrms_candidates", tid, candidate_id, {"stage": "offer", "updated_at": utc_now_iso()})
            self._log(tid, actor, "offer.made", "hrms_candidate", candidate_id)
        return self._offer_view(tid, cid, self._get("hrms_offers", tid, offer_id, "Offer"), True)

    def _offer_view(self, tid: str, cid: str, o: Dict[str, Any], with_pay: bool) -> Dict[str, Any]:
        out = {k: o[k] for k in ("id", "offer_no", "designation", "joining_on", "valid_until", "status", "terms", "created_at")}
        if with_pay:
            company = self.tenancy.get_company(tid, cid) or {}
            out.update(annual_ctc=float(o["annual_ctc"]), structure_id=o["structure_id"], salary=json.loads(o["salary_json"]), company=company.get("legal_name") or company.get("name", ""), company_address=company.get("address") or "", signed_by=self._user_name(tid, o["created_by"]))
        return out

    def answer_offer(self, tid: str, cid: str, offer_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        answer = choice(data.get("answer"), "Answer", ("accepted", "declined"))
        with self.db.transaction(tid):
            o = self._get("hrms_offers", tid, offer_id, "Offer", cid)
            if o["status"] != "sent":
                raise ValueError("This offer already has an answer")
            self._update("hrms_offers", tid, offer_id, {"status": answer})
            self._log(tid, actor, f"offer.{answer}", "hrms_candidate", o["candidate_id"])
        return {"status": answer}

    def hire(self, tid: str, cid: str, candidate_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Turn a candidate with an accepted offer into an employee with that salary."""
        with self.db.transaction(tid):
            self.db.lock_row("hrms_candidates", tid, candidate_id)
            c = self._get("hrms_candidates", tid, candidate_id, "Candidate", cid)
            if c["stage"] == "hired":
                raise ValueError("This person has already been hired")
            offer = next((o for o in self._rows("hrms_offers", tid, candidate_id=candidate_id) if o["status"] == "accepted"), None)
            if not offer:
                raise ValueError("Record that the offer was accepted first")
            job = self._get("hrms_jobs", tid, c["job_id"], "Position")
            joined = iso_date(data.get("joined_on") or offer["joining_on"], "Joining date")
            employee = self.create_employee(tid, cid, {
                "full_name": c["full_name"], "joined_on": joined, "designation": offer["designation"], "department_id": job["department_id"], "manager_id": data.get("manager_id") or None,
                "employment_type": data.get("employment_type") or "probation", "personal_phone": c["phone"], "personal_email": c["email"]}, actor)
            self.set_salary(tid, cid, employee["id"], {"structure_id": offer["structure_id"], "amount": offer["annual_ctc"], "basis": "ctc", "effective_from": joined, "reason": f"Offer {offer['offer_no']}"}, actor)
            if c["file_key"]:
                self._copy_file(tid, cid, c, employee["id"], actor)
            self._update("hrms_candidates", tid, candidate_id, {"stage": "hired", "employee_id": employee["id"], "updated_at": utc_now_iso()})
            if len(self._rows("hrms_candidates", tid, job_id=job["id"], stage="hired")) >= job["openings"]:
                self._update("hrms_jobs", tid, job["id"], {"status": "filled"})
            self._log(tid, actor, "candidate.hired", "hrms_candidate", candidate_id, {"employee_id": employee["id"]})
        return {"employee_id": employee["id"]}

    def _copy_file(self, tid: str, cid: str, c: Dict[str, Any], employee_id: str, actor: str) -> None:
        doc_id = new_id("doc")
        self.storage.put(tid, f"hrms/documents/{doc_id}", self.storage.get(tid, c["file_key"]), c["file_type"])
        self._insert("hrms_documents", {"id": doc_id, "tenant_id": tid, "company_id": cid, "employee_id": employee_id, "kind": "other", "name": "Résumé", "file_key": f"hrms/documents/{doc_id}", "file_name": c["file_name"], "file_type": c["file_type"],
                                        "added_by": actor, "created_at": utc_now_iso()})
