from __future__ import annotations

import datetime as dt
from typing import Any, Dict

from packages.modules.hrms.common import days_between, month_range, next_month
from packages.modules.hrms.salaries import tax_year_of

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
        svc.more_sample_data(tid, cid, ids, actor)
    return {"status": "loaded"}
