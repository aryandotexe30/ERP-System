from __future__ import annotations

import datetime as dt
from typing import Any, Dict

from packages.core.utils import to_decimal

SAMPLE_ITEMS = [
    # sku, name, category, uom, standard cost, opening stock
    ("MFG-SHEET", "MS Sheet 2mm", "Raw Material", "KG", 72, 2000),
    ("MFG-ROD", "SS Shaft Rod 20mm", "Raw Material", "MTR", 310, 300),
    ("MFG-MOTOR", "Motor 1HP", "Bought Out", "PCS", 2450, 120),
    ("MFG-SEAL", "Mechanical Seal", "Bought Out", "PCS", 145, 400),
    ("MFG-BOLT", "Bolt M8", "Hardware", "PCS", 3.5, 5000),
    ("MFG-PAINT", "Enamel Paint", "Consumable", "LTR", 220, 100),
]


def load_sample_data(svc: Any, tid: str, cid: str, actor: str) -> Dict[str, Any]:
    """A small pump factory, so the screens have something to show. Uses its own MFG- items."""
    inventory = svc.inventory
    if inventory.get_item(tid, "MFG-PUMP"):
        raise ValueError("The sample data is already loaded")
    ref = ("mfg_sample_data", "opening")
    with svc.db.transaction(tid):
        svc.setup(tid, cid)
        main = svc._warehouse(tid, cid, None)
        ids: Dict[str, str] = {}
        opening = to_decimal(0)
        for sku, name, category, uom, cost, stock in SAMPLE_ITEMS:
            item = inventory.create_item(tid, cid, sku, name, category=category, uom=uom, standard_cost=cost)
            ids[sku] = item["id"]
            opening += svc._move(tid, cid, item, main, to_decimal(stock), "opening", ref, actor, to_decimal(cost))
        svc._journal(tid, cid, [("1200", opening), ("3000", -opening)], "Opening stock for manufacturing sample data", ref, actor)
        for sku, name, category, uom, price in (
            ("MFG-PUMP", "Monoblock Pump 1HP", "Finished Goods", "PCS", 6200),
            ("MFG-CASING", "Pump Casing", "Sub-assembly", "PCS", 950),
            ("MFG-FASTKIT", "Fastener Kit", "Phantom Kit", "SET", 45),
            ("MFG-SCRAP", "MS Scrap", "Scrap", "KG", 28),
        ):
            ids[sku] = inventory.create_item(tid, cid, sku, name, category=category, uom=uom, selling_price=price)["id"]

        shift = svc.create_shift(tid, cid, {"code": "GEN", "name": "General shift", "start_time": "09:00", "end_time": "17:30", "break_minutes": 30}, actor)
        centers = {}
        for code, name, kind, labour, machine, overhead in (
            ("FAB", "Fabrication", "machine", 120, 180, 60),
            ("CNC", "CNC Machining", "machine", 150, 420, 90),
            ("ASM", "Assembly Line", "assembly", 110, 0, 50),
        ):
            centers[code] = svc.create_work_center(tid, cid, {
                "code": code, "name": name, "center_type": kind, "labour_rate": labour, "machine_rate": machine,
                "overhead_rate": overhead, "efficiency_pct": 90, "shift_ids": [shift["id"]]}, actor)["id"]
        for wc, code, name in (("FAB", "PRESS-1", "Hydraulic Press 1"), ("CNC", "CNC-1", "CNC Lathe 1"), ("CNC", "CNC-2", "CNC Lathe 2")):
            svc.create_machine(tid, cid, {"work_center_id": centers[wc], "code": code, "name": name}, actor)

        casing_route = svc.create_routing(tid, cid, {"code": "RT-CASING", "name": "Casing", "operations": [
            {"seq": 10, "name": "Cut and press", "work_center_id": centers["FAB"], "setup_minutes": 20, "run_minutes": 4},
            {"seq": 20, "name": "Bore and face", "work_center_id": centers["CNC"], "setup_minutes": 30, "run_minutes": 9},
        ]}, actor)
        pump_route = svc.create_routing(tid, cid, {"code": "RT-PUMP", "name": "Pump assembly", "operations": [
            {"seq": 10, "name": "Turn shaft", "work_center_id": centers["CNC"], "setup_minutes": 15, "run_minutes": 6},
            {"seq": 20, "name": "Assemble", "work_center_id": centers["ASM"], "setup_minutes": 5, "run_minutes": 18,
             "instructions": "Fit the seal dry. Torque casing bolts to 22 Nm in a cross pattern."},
            {"seq": 30, "name": "Pressure test", "work_center_id": centers["ASM"], "run_minutes": 5, "qc_required": True},
        ]}, actor)

        for body in (
            {"item_id": ids["MFG-FASTKIT"], "is_phantom": True, "lines": [
                {"item_id": ids["MFG-BOLT"], "qty": 8, "issue_method": "backflush"}]},
            {"item_id": ids["MFG-CASING"], "routing_id": casing_route["id"], "lines": [
                {"item_id": ids["MFG-SHEET"], "qty": 6.5, "scrap_pct": 4, "operation_seq": 10}],
             "outputs": [{"item_id": ids["MFG-SCRAP"], "output_type": "scrap", "qty": 0.25, "unit_value": 28}]},
            {"item_id": ids["MFG-PUMP"], "routing_id": pump_route["id"], "lines": [
                {"item_id": ids["MFG-ROD"], "qty": 0.35, "operation_seq": 10},
                {"item_id": ids["MFG-CASING"], "qty": 1, "operation_seq": 20},
                {"item_id": ids["MFG-MOTOR"], "qty": 1, "operation_seq": 20},
                {"item_id": ids["MFG-SEAL"], "qty": 1, "scrap_pct": 2, "operation_seq": 20},
                {"item_id": ids["MFG-FASTKIT"], "qty": 1, "operation_seq": 20},
                {"item_id": ids["MFG-PAINT"], "qty": 0.12, "issue_method": "backflush", "operation_seq": 20}]},
        ):
            svc.activate_bom(tid, cid, svc.create_bom(tid, cid, body, actor)["id"], actor)

        casing = svc.create_work_order(tid, cid, {"item_id": ids["MFG-CASING"], "qty": 40}, actor)
        svc.release_work_order(tid, cid, casing["id"], {}, actor)
        svc.issue_materials(tid, cid, casing["id"], {}, actor)
        first, second = svc.get_work_order(tid, cid, casing["id"])["job_cards"]
        svc.report_job_card(tid, cid, first["id"], {"minutes": 190, "qty_good": 40, "operator_name": "Suresh", "complete": True}, actor)
        svc.report_job_card(tid, cid, second["id"], {"minutes": 260, "qty_good": 24, "qty_rejected": 1, "reject_reason": "Bore oversize", "operator_name": "Meena"}, actor)
        svc.receive_production(tid, cid, casing["id"], {"qty_good": 24}, actor)

        pump = svc.create_work_order(tid, cid, {"item_id": ids["MFG-PUMP"], "qty": 20, "priority": 2}, actor)
        svc.release_work_order(tid, cid, pump["id"], {}, actor)
        svc.create_work_order(tid, cid, {"item_id": ids["MFG-PUMP"], "qty": 50}, actor)

        for sku, days in (("MFG-PUMP", 3), ("MFG-CASING", 2)):
            svc.set_item_params(tid, cid, {"item_id": ids[sku], "lead_time_days": days, "lot_policy": "min_multiple", "lot_size": 10}, actor)
        for week, qty in enumerate((60, 45, 70, 55, 80, 65)):
            day = dt.date.today() + dt.timedelta(days=7 * week)
            svc.set_forecast(tid, cid, {"item_id": ids["MFG-PUMP"], "week": day.isoformat(), "qty": qty}, actor)
    return {"status": "loaded", "items": len(ids)}

