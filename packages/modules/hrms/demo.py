from __future__ import annotations

import base64
import datetime as dt
from typing import Any, Dict

from packages.modules.hrms.common import days_between, month_range, next_month
from packages.modules.hrms.salaries import tax_year_of

# A one-page PDF that says "Sample document".
SAMPLE_PDF = base64.b64encode(
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 420 200]/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>endobj\n"
    b"4 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n5 0 obj<</Length 46>>stream\nBT /F1 20 Tf 40 100 Td (Sample document) Tj ET\nendstream endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF").decode("ascii")

# Invented people. (number, name, designation, department, manager, joined years ago, yearly cost to company, gender, born, overtime)
PEOPLE = (
    ("TA-01", "Meera Kulkarni", "Plant head", "Production", None, 7, 1500000, "female", "1982-03-14", False),
    ("TA-02", "Sanjay Patil", "Production supervisor", "Production", "TA-01", 6, 540000, "male", "1986-07-02", False),
    ("TA-03", "Ramesh Gawde", "Machine operator", "Production", "TA-02", 4, 276000, "male", "1991-11-20", True),
    ("TA-04", "Lata Shinde", "Assembler", "Production", "TA-02", 2, 222000, "female", "1996-01-09", True),
    ("TA-05", "Imran Sheikh", "Welder", "Production", "TA-02", 1, 252000, "male", "1993-05-27", True),
    ("TA-06", "Kavita Rao", "Accountant", "Accounts", "TA-01", 3, 480000, "female", "1990-09-18", False),
    ("TA-07", "Nikhil Joshi", "Sales executive", "Sales", "TA-01", 2, 600000, "male", "1994-12-05", False),
    ("TA-08", "Farida Khan", "Store keeper", "Stores", "TA-01", 5, 300000, "female", "1988-08-30", False),
)


def load_sample_data(svc: Any, tid: str, cid: str, actor: str) -> Dict[str, Any]:
    """A small factory's staff with two months paid and this month under way, so every screen has something to show."""
    if svc._rows("hrms_employees", tid, company_id=cid):
        raise ValueError("Sample data can only be loaded before the first employee is added")
    with svc.db.transaction(tid):
        svc.ensure_defaults(tid, cid, actor)
        if not svc.get_settings(tid, cid)["confirmed"]:
            svc.save_settings(tid, cid, {}, actor)
        today = svc.today(tid, cid)
        this_month = today.isoformat()[:7]
        first_paid = next_month(this_month, -2)
        structure = svc.list_structures(tid, cid)[0]["id"]
        departments = {name: svc.save_department(tid, cid, {"name": name}, actor)["id"] for name in ("Production", "Accounts", "Sales", "Stores")}
        ids: Dict[str, str] = {}
        for n, (no, name, title, department, manager, years, ctc, gender, born, overtime) in enumerate(PEOPLE, 1):
            ids[no] = svc.create_employee(tid, cid, {
                "employee_no": no, "full_name": name, "designation": title, "department_id": departments[department], "manager_id": ids.get(manager or ""), "gender": gender, "date_of_birth": born,
                "joined_on": dt.date(today.year - years, 1 + n % 9, 1).isoformat(), "overtime_eligible": overtime, "biometric_id": str(100 + n), "work_email": f"{name.split()[0].lower()}@example.com"}, actor)["id"]
            svc.save_profile(tid, cid, ids[no], {"pan": f"ABCPX{1000 + n}K", "uan": f"1000000000{n:02d}", "bank_name": "Sample Bank", "account_no": f"00000012345{n:02d}", "ifsc": "HDFC0000001", "esi_no": f"31000000{n:02d}"}, actor)
            svc.set_salary(tid, cid, ids[no], {"structure_id": structure, "amount": ctc, "basis": "ctc", "effective_from": f"{first_paid}-01"}, actor)
        for no, target in (("TA-03", 6.5), ("TA-06", 11), ("TA-08", 14)):
            earned = next(b for b in svc.leave_balances(tid, cid, ids[no]) if b["code"] == "EL")
            svc.adjust_leave(tid, cid, ids[no], {"leave_type_id": earned["leave_type_id"], "balance": target, "note": "Brought from the old register"}, actor)

        # Punches: everyone works 09:30 to 18:30 with small, repeatable differences.
        rows = []
        for day in days_between(month_range(first_paid)[0], today - dt.timedelta(days=1)):
            if day.weekday() == 6:
                continue
            for n in range(1, len(PEOPLE) + 1):
                wobble = (day.day * 7 + n * 5) % 17
                if day.isoformat() == f"{next_month(first_paid)}-11" and n == 4:  # one day off without pay
                    continue
                late = 24 if (day.day + n) % 13 == 0 else 0
                extra = 105 if PEOPLE[n - 1][9] and day.weekday() == 2 else 0
                start = dt.datetime.combine(day, dt.time(9, 20)) + dt.timedelta(minutes=wobble + late)
                rows.append({"device_id": str(100 + n), "time": start.strftime("%Y-%m-%d %H:%M")})
                rows.append({"device_id": str(100 + n), "time": (dt.datetime.combine(day, dt.time(18, 32)) + dt.timedelta(minutes=wobble + extra)).strftime("%Y-%m-%d %H:%M")})
        svc.import_punches(tid, cid, {"rows": rows}, actor)

        svc.mark_attendance(tid, cid, {"employee_ids": [ids["TA-04"]], "work_date": f"{next_month(first_paid)}-11", "status": "absent"}, actor)
        # What the plant head was paid before this payroll began, so that the income tax comes out right.
        svc.save_declaration(tid, cid, ids["TA-01"], {"tax_year": tax_year_of(first_paid), "regime": "new", "previous_salary": 125000 * max(0, (int(first_paid[5:]) - 4) % 12), "previous_tax": 8125 * max(0, (int(first_paid[5:]) - 4) % 12)}, actor)
        svc.decide_loan(tid, cid, svc.request_loan(tid, cid, ids["TA-03"], {"kind": "loan", "amount": 30000, "instalment": 5000, "recover_from": first_paid, "reason": "School fees"}, actor)["id"], {"decision": "approved"}, actor)
        for period in (first_paid, next_month(first_paid)):
            svc.approve_overtime(tid, cid, {"period": period}, actor)
            run = svc.create_run(tid, cid, {"period": period}, actor)
            svc.approve_run(tid, cid, run["id"], {}, actor)
            svc.pay_run(tid, cid, run["id"], {"paid_on": min(month_range(period)[1] + dt.timedelta(days=5), today).isoformat()}, actor)

        kinds = {t["code"]: t["id"] for t in svc.list_leave_types(tid, cid)}
        ahead = today + dt.timedelta(days=(7 - today.weekday()) % 7 + 1)  # a coming Tuesday
        svc.request_leave(tid, cid, ids["TA-06"], {"leave_type_id": kinds["EL"], "from_date": ahead.isoformat(), "to_date": (ahead + dt.timedelta(days=2)).isoformat(), "reason": "Family wedding"}, actor)
        svc.request_leave(tid, cid, ids["TA-04"], {"leave_type_id": kinds["CL"], "from_date": (ahead + dt.timedelta(days=3)).isoformat(), "half_day": True, "reason": "Bank work"}, actor)
        svc.submit_claim(tid, cid, ids["TA-07"], {"spent_on": (today - dt.timedelta(days=3)).isoformat(), "category": "travel", "description": "Customer visits in Nashik", "amount": 2840}, actor)
        done = svc.submit_claim(tid, cid, ids["TA-08"], {"spent_on": (today - dt.timedelta(days=6)).isoformat(), "category": "office", "description": "Labels and marker pens", "amount": 615}, actor)
        svc.decide_claim(tid, cid, done["id"], {"decision": "approved"}, actor)
        for month_day, name in (("01-26", "Republic Day"), ("08-15", "Independence Day"), ("10-02", "Gandhi Jayanti")):
            svc.add_holiday(tid, cid, {"holiday_date": f"{today.year + 1}-{month_day}", "name": name}, actor)
        if not svc.employee_for_user(tid, cid, actor):  # so that My HR has something to show as well
            svc.link_login(tid, cid, ids["TA-01"], {"user_id": actor}, actor)
        _records_and_hiring(svc, tid, cid, ids, actor, today)
        _reviews_and_training(svc, tid, cid, ids, actor, today)
    return {"status": "loaded"}


def _records_and_hiring(svc: Any, tid: str, cid: str, ids: Dict[str, str], actor: str, today: dt.date) -> None:
    day = lambda step: (today + dt.timedelta(days=step)).isoformat()  # noqa: E731
    for no, kind, name, number, expires in (
            ("TA-03", "licence", "Forklift licence", "MH-FL-20391", day(21)), ("TA-05", "certificate", "Welder qualification", "WQ-1182", day(48)), ("TA-07", "licence", "Driving licence", "MH15 2019", day(400)), ("TA-08", "aadhaar", "Aadhaar card", "4821", None)):
        svc.add_document(tid, cid, ids[no], {"kind": kind, "name": name, "number": number, "expires_on": expires, "file": {"filename": f"{name.lower().replace(' ', '-')}.pdf", "content_type": "application/pdf", "content": SAMPLE_PDF}}, actor)
    for name, kind, serial, value, no in (
            ("Dell laptop", "laptop", "DL-5510-01", 52000, "TA-06"), ("Dell laptop", "laptop", "DL-5510-02", 52000, "TA-07"), ("Samsung phone", "phone", "SM-A15-11", 14500, "TA-07"), ("Welding helmet and gloves", "tools", "", 3800, "TA-05"),
            ("Vernier caliper", "tools", "MIT-530", 4200, "TA-03"), ("Office laptop", "laptop", "LN-T14-03", 48000, None)):
        asset = svc.save_asset(tid, cid, {"name": name, "category": kind, "serial_no": serial, "value": value}, actor)["id"]
        if no:
            svc.move_asset(tid, cid, asset, {"action": "give", "employee_id": ids[no], "date": day(-90)}, actor)

    production = next(d["id"] for d in svc.list_departments(tid, cid) if d["name"] == "Production")
    job = svc.save_job(tid, cid, {"title": "CNC operator", "department_id": production, "openings": 2, "needed_by": day(30), "reason": "Second shift from next month", "description": "Runs a two-axis CNC lathe. Reads drawings and checks sizes."}, actor)["id"]
    svc.decide_job(tid, cid, job, {"decision": "approved"}, actor)
    svc.save_job(tid, cid, {"title": "Accounts assistant", "openings": 1, "needed_by": day(60), "reason": "GST work has grown"}, actor)
    people = {}
    for name, source, years, expected in (("Amit Jadhav", "referral", 4, 312000), ("Pooja Nair", "job_site", 2, 264000), ("Suresh Yadav", "walk_in", 6, 360000), ("Deepak More", "job_site", 1, 216000), ("Ganesh Kale", "agency", 5, 330000)):
        people[name] = svc.save_candidate(tid, cid, {"job_id": job, "full_name": name, "phone": f"90000000{len(people):02d}", "source": source, "experience_years": years, "expected_ctc": expected, "notice_days": 15}, actor)["id"]
    svc.move_candidate(tid, cid, people["Pooja Nair"], {"stage": "shortlisted"}, actor)
    done = svc.plan_interview(tid, cid, people["Amit Jadhav"], {"interviewer_id": ids["TA-02"], "date": day(-3), "time": "11:00", "place": "Factory office"}, actor)["id"]
    svc.finish_interview(tid, cid, done, {"rating": 4, "recommend": "yes", "feedback": "Set up the lathe alone and found the wrong offset."}, actor)
    svc.plan_interview(tid, cid, people["Suresh Yadav"], {"interviewer_id": ids["TA-01"], "date": day(2), "time": "15:30", "place": "Factory office"}, actor)
    joining = next_month(today.isoformat()[:7]) + "-01"
    svc.make_offer(tid, cid, people["Amit Jadhav"], {"designation": "CNC operator", "joining_on": joining, "valid_until": day(10), "annual_ctc": 306000, "structure_id": svc.list_structures(tid, cid)[0]["id"]}, actor)


def _reviews_and_training(svc: Any, tid: str, cid: str, ids: Dict[str, str], actor: str, today: dt.date) -> None:
    year = tax_year_of(today.isoformat()[:7])
    svc.start_cycle(tid, cid, {"name": f"Yearly review {year}-{str(year + 1)[2:]}", "from_date": f"{year}-04-01", "to_date": f"{year + 1}-03-31"}, actor)
    reviews = {r["employee_id"]: r["id"] for r in svc.list_cycles(tid, cid)[0]["reviews"]}
    goals = {
        "TA-02": [("Deliver on time", "Orders finished by the promised date", 95, "%", 50, 91), ("Deliver on time", "Machine hours lost in a month, saved", 40, "hours", 20, 26), ("Grow the team", "Operators trained on a second machine", 4, "people", 30, 3)],
        "TA-07": [("Grow sales", "New customers", 24, "customers", 40, 17), ("Grow sales", "Order value", 60, "lakh", 40, 44), ("Get paid", "Invoices collected within 45 days", 85, "%", 20, 72)],
        "TA-06": [("Clean books", "Returns filed before the due date", 12, "returns", 60, 9), ("Clean books", "Bank matched every week", 52, "weeks", 40, 37)],
    }
    for no, rows in goals.items():
        view = svc.set_goals(tid, cid, reviews[ids[no]], {"goals": [{"objective": o, "measure": m, "target": t, "unit": u, "weight": w} for o, m, t, u, w, _ in rows]}, actor)
        svc.update_progress(tid, cid, view["id"], {"goals": [{"id": g["id"], "achieved": row[5]} for g, row in zip(view["goals"], rows)]}, actor)
    floor = [ids[no] for no in ("TA-02", "TA-03", "TA-04", "TA-05")]
    held = svc.save_course(tid, cid, {"title": "Fire safety and first aid", "trainer": "Safety officer", "held_on": (today - dt.timedelta(days=325)).isoformat(), "hours": 4, "place": "Factory", "valid_months": 12, "employee_ids": floor}, actor)["id"]
    svc.record_course(tid, cid, held, {"people": [{"employee_id": e, "status": "attended"} for e in floor[:3]]}, actor)
    svc.save_course(tid, cid, {"title": "Reading engineering drawings", "trainer": "Sanjay Patil", "held_on": (today + dt.timedelta(days=9)).isoformat(), "hours": 6, "place": "Training room", "employee_ids": floor[1:]}, actor)
