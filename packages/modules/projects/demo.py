from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Tuple

from packages.modules.projects.common import shift_workdays

TEAM = [
    ("Sunil Patil", "Project engineer", 420, 1100), ("Meena Kulkarni", "Design engineer", 380, 1000), ("Imran Shaikh", "Site supervisor", 300, 800),
    ("Ganesh More", "Fitter", 190, 500), ("Kavita Rao", "Energy consultant", 520, 1500),
]


def load_sample_data(svc: Any, tid: str, cid: str, actor: str) -> Dict[str, Any]:
    """Four projects at different stages, with a team, hours, materials and invoices. Uses its own PJ- items."""
    inventory, sales, procurement = svc.inventory, svc.services.get("sales"), svc.services.get("procurement")
    if inventory.get_item(tid, "PJ-PIPE"):
        raise ValueError("The sample data is already loaded")
    today = dt.date.today()
    back = lambda days: (today - dt.timedelta(days=days)).isoformat()  # noqa: E731
    with svc.db.transaction(tid):
        svc.setup(tid, cid, actor)
        store = next(w["id"] for w in inventory.list_warehouses(tid, cid) if w["code"] == "MAIN")
        items: Dict[str, str] = {}
        for sku, name, uom, cost, price, qty in (
                ("PJ-PIPE", "GI Pipe 80mm", "MTR", 640, 860, 200), ("PJ-PANEL", "Pump control panel", "PCS", 18500, 24500, 4), ("PJ-CABLE", "Armoured cable 4 core", "MTR", 310, 420, 300)):
            items[sku] = inventory.create_item(tid, cid, sku, name, category="Project material", uom=uom, standard_cost=cost, selling_price=price)["id"]
            inventory.record_stock_movement(tid, cid, items[sku], store, qty, unit_cost=cost, movement_type="opening", ref_type="opening", ref_id=sku, actor_id=actor)
            svc._journal(tid, cid, [("1200", qty * cost), ("3000", -qty * cost)], f"Opening stock: {name}", ("opening", items[sku]), actor)

        # With HR installed the team comes from there. Otherwise it is created here.
        team = [p for p in svc.list_people(tid, cid) if p["status"] == "active"][:5]
        have = {p["name"] for p in team}
        for name, designation, cost, rate in TEAM:
            if len(team) < 5 and name not in have:
                team.append(svc.save_person(tid, cid, None, {"name": name, "designation": designation, "cost_rate": cost, "bill_rate": rate}, actor))
        for person, (_, _, _, rate) in zip(team, TEAM):
            if not person["bill_rate"]:
                svc.save_person(tid, cid, person["id"], {"bill_rate": rate}, actor)
        engineer, designer, site, fitter, consultant = (p["id"] for p in team)

        customers = sales.list_customers(tid, cid) if sales else []
        if sales and len(customers) < 2:
            customers += [sales.create_customer(tid, cid, code, name) for code, name in (("PJ-C1", "Konkan Water Works"), ("PJ-C2", "Deccan Cold Chain Pvt Ltd"))]
        who = lambda i: {"customer_id": customers[i % len(customers)]["id"]} if customers else {"customer_name": ("Konkan Water Works", "Deccan Cold Chain Pvt Ltd")[i % 2]}  # noqa: E731
        templates = {t["name"]: t["id"] for t in svc.list_templates(tid, cid)}

        def task_ids(project_id: str) -> Dict[str, str]:
            return {t["name"]: t["id"] for t in svc.get_plan(tid, cid, project_id)["tasks"]}

        def log(project_id: str, person: str, task: str, start_ago: int, days: int, hours: float, approve: bool = True, week: int = 6) -> None:
            ids: List[str] = []
            first = today - dt.timedelta(days=start_ago)
            for i in range(days):
                date = shift_workdays(first, i, week)
                if date <= today:
                    ids.append(svc.log_time(tid, cid, {"project_id": project_id, "person_id": person, "task_id": task, "work_date": date.isoformat(), "hours": hours}, actor, True)["id"])
            if approve and ids:
                svc.decide_time(tid, cid, {"ids": ids, "decision": "approved"}, actor)

        def progress(tasks: Dict[str, str], *done: Tuple[str, int]) -> None:
            for name, value in done:
                svc.update_task(tid, cid, tasks[name], {"progress_pct": value}, actor)

        # 1. A healthy milestone project, part way through
        pump = svc.create_project(tid, cid, {
            "name": "Pump house installation", "description": "Supply and installation of two pump sets with panel and piping.", **who(0), "billing_method": "milestone",
            "contract_value": 1450000, "manager_id": engineer, "start_date": back(22), "end_date": (today + dt.timedelta(days=20)).isoformat(), "sac_code": "9954",
            "template_id": templates["Machine supply and installation"], "budgets": {"labour": 190000, "material": 620000, "expense": 60000, "subcontract": 120000}}, actor)["id"]
        t = task_ids(pump)
        for name, person in (("Site survey", site), ("Drawings", designer), ("Buy bought-out parts", engineer), ("Fabrication and assembly", fitter), ("Installation", site), ("Testing and commissioning", engineer), ("Operator training", engineer)):
            svc.update_task(tid, cid, t[name], {"assignee_id": person}, actor)
        svc.set_project_status(tid, cid, pump, {"status": "active"}, actor)
        progress(t, ("Site survey", 100), ("Drawings", 100), ("Drawings approved by customer", 100), ("Buy bought-out parts", 100), ("Fabrication and assembly", 85))
        log(pump, site, t["Site survey"], 22, 2, 8)
        log(pump, designer, t["Drawings"], 20, 5, 8)
        log(pump, engineer, t["Buy bought-out parts"], 13, 5, 4)
        log(pump, fitter, t["Fabrication and assembly"], 13, 8, 9)
        log(pump, fitter, t["Fabrication and assembly"], 4, 3, 9, approve=False)
        for sku, qty, task in (("PJ-PIPE", 110, "Fabrication and assembly"), ("PJ-PANEL", 2, "Buy bought-out parts"), ("PJ-CABLE", 140, "Fabrication and assembly")):
            svc.issue_material(tid, cid, pump, {"item_id": items[sku], "warehouse_id": store, "qty": qty, "task_id": t[task]}, actor)
        svc.add_expense(tid, cid, pump, {"description": "Truck hire to site", "amount": 14500, "tax_rate": 5, "paid_by": "bank", "cost_date": back(9)}, actor)
        if procurement:
            vendors = procurement.list_vendors(tid, cid) or [procurement.create_vendor(tid, cid, "PJ-V1", "Shivam Civil Contractors")]
            svc.add_expense(tid, cid, pump, {"description": "Civil foundation work", "category": "subcontract", "amount": 85000, "tax_rate": 18, "tds_rate": 1, "paid_by": "bill",
                                             "vendor_id": vendors[0]["id"], "bill_no": "SC-118", "cost_date": back(12)}, actor)
        first = svc.create_invoice(tid, cid, pump, {"milestone_ids": [t["Drawings approved by customer"]], "issue_date": back(14)}, actor)
        if customers and hasattr(svc.finance, "record_payment"):
            svc.finance.record_payment(tid, cid, "inbound", "customer", customers[0]["id"], first["grand_total"], invoice_id=first["invoice_id"], payment_date=back(5), reference="NEFT", actor_id=actor)

        # 2. Advisory work charged by the hour, with hours ready to invoice
        audit = svc.create_project(tid, cid, {
            "name": "Energy audit and advisory", **who(1), "billing_method": "time_materials", "manager_id": consultant, "start_date": back(13),
            "template_id": templates["Consulting by the hour"], "work_week": 5, "sac_code": "9983", "markup_pct": 10}, actor)["id"]
        t = task_ids(audit)
        for name in t:
            svc.update_task(tid, cid, t[name], {"assignee_id": consultant}, actor)
        svc.set_project_status(tid, cid, audit, {"status": "active"}, actor)
        log(audit, consultant, t["Study and findings"], 13, 6, 6, week=5)
        log(audit, consultant, t["Study and findings"], 4, 3, 5, approve=False, week=5)
        progress(t, ("Study and findings", 85))
        svc.add_expense(tid, cid, audit, {"description": "Travel to plant", "amount": 6200, "paid_by": "bank", "is_billable": True, "cost_date": back(9)}, actor)

        # 3. A fixed-price job that has gone over its budget
        retrofit = svc.create_project(tid, cid, {
            "name": "Control panel retrofit", **who(0), "billing_method": "fixed", "contract_value": 110000, "manager_id": engineer, "start_date": back(26), "end_date": back(3),
            "budgets": {"labour": 24000, "material": 46000, "expense": 5000}}, actor)["id"]
        ids: Dict[str, str] = {}
        for name, person, start_ago, end_ago, hours, after in (
                ("Remove old panel", fitter, 26, 23, 24, None), ("Wire new panel", fitter, 22, 10, 80, "Remove old panel"), ("Test and hand over", engineer, 9, 3, 24, "Wire new panel")):
            ids[name] = svc.create_task(tid, cid, retrofit, {"name": name, "assignee_id": person, "start_date": back(start_ago), "end_date": back(end_ago), "est_hours": hours, "after": [ids[after]] if after else []}, actor)["id"]
        svc.set_project_status(tid, cid, retrofit, {"status": "active"}, actor)
        progress(ids, ("Remove old panel", 100), ("Wire new panel", 100), ("Test and hand over", 25))
        log(retrofit, site, ids["Remove old panel"], 26, 4, 8)
        log(retrofit, engineer, ids["Wire new panel"], 20, 9, 8)
        svc.issue_material(tid, cid, retrofit, {"item_id": items["PJ-PANEL"], "warehouse_id": store, "qty": 2}, actor)
        svc.issue_material(tid, cid, retrofit, {"item_id": items["PJ-CABLE"], "warehouse_id": store, "qty": 90}, actor)
        svc.create_invoice(tid, cid, retrofit, {"contract_percent": 40, "note": "Control panel retrofit: 40% advance", "issue_date": back(25), "due_date": back(10)}, actor)

        # 4. Won, not started
        start = shift_workdays(today + dt.timedelta(days=7), 0, 6)
        svc.create_project(tid, cid, {
            "name": "Cold storage pump skids", **who(1), "billing_method": "milestone", "contract_value": 2280000, "manager_id": engineer, "start_date": start.isoformat(),
            "template_id": templates["Machine supply and installation"], "sac_code": "9954", "budgets": {"labour": 260000, "material": 1150000, "expense": 90000, "subcontract": 150000}}, actor)
    return {"status": "loaded"}
