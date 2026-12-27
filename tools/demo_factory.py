"""Factory and quality stories for the demo company: job work, a design change, stoppages, a rejected lot and a material plan.

The story is counted back from the last day, so it fits a short build as well as the full nine months.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Dict, List, Optional

from packages.modules.documents.india import gstin_check_digit

POWDER, COATED = "RM-POWDER", "SA-CASING-PC"
COATING_RATE = 85
STOPPAGES = [  # days before the last one, centre, machine, minutes, kind, reason
    (27, "CNC", "CNC-1", 95, "unplanned", "Coolant pump tripped"),
    (20, "FAB", "PRESS-1", 70, "unplanned", "Hydraulic hose leaking"),
    (16, "CNC", "CNC-2", 60, "planned", "Monthly cleaning and greasing"),
    (12, "ASM", None, 45, "unplanned", "Power cut"),
    (5, "CNC", "CNC-2", 80, "unplanned", "Tool holder worn, waiting for a spare"),
]


def add_factory_story(demo: Any, today: Any) -> None:
    """Set up the coated casing, then put the events on the calendar."""
    story = FactoryStory(demo, today)
    story.set_up()
    story.schedule()


def plan_materials(demo: Any) -> None:
    """Today's master schedule and material plan, made after the forecast is in."""
    m, k, who, vendors, i = demo.mfg, demo.k, demo.user["plant"], demo.vendors, demo.items
    for sku, days, lot, safety, vendor in (
        ("FG-PUMP1", 3, 20, 20, None), ("FG-PUMP2", 3, 10, 10, None), ("SA-CASING", 2, 20, 40, None), (COATED, 10, 10, 60, "coat"),
        ("RM-SHEET", 5, 100, 1000, "steel"), ("RM-ROD", 5, 10, 60, "steel"), ("BO-BOLT", 5, 500, 2000, "steel"),
        ("BO-MOTOR1", 7, 10, 50, "motor"), ("BO-MOTOR2", 7, 10, 30, "motor"), ("BO-SEAL", 5, 50, 150, "valve"), (POWDER, 5, 25, 10, "powder"),
    ):
        m.set_item_params(*k, {
            "item_id": i[sku], "lead_time_days": days, "lot_policy": "min_multiple", "lot_size": lot, "safety_stock": safety,
            "vendor_id": vendors[vendor]["id"] if vendor else None, **({"supply_type": "subcontract"} if sku == COATED else {})}, who)
    for week, qty in enumerate((22, 25, 20, 28, 25, 30)):
        m.set_forecast(*k, {"item_id": i["FG-PUMP2"], "week": (dt.date.today() + dt.timedelta(days=7 * week)).isoformat(), "qty": qty}, who)
    m.generate_mps(*k, {"weeks": 6}, who)
    m.run_mrp(*k, {"weeks": 6}, who)


class FactoryStory:
    def __init__(self, demo: Any, today: Any) -> None:
        self.demo, self.end = demo, today
        self.mfg, self.qms, self.proc, self.k = demo.mfg, demo.qms, demo.proc, demo.k

    def set_up(self) -> None:
        demo, k, plant = self.demo, self.k, self.demo.user["plant"]
        for sku, name, group, unit, hsn, cost, price in (
            (POWDER, "Epoxy Powder, Blue", "Raw material", "KG", "3907", 260, 0), (COATED, "Pump Casing, Powder Coated", "Sub-assembly", "PCS", "8413", 0, 1390)):
            demo.items[sku] = demo.inv.create_item(*k, sku, name, category=group, uom=unit, hsn_sac=hsn, standard_cost=cost, selling_price=price, tax_rate=18,
                                                   can_be_sold=bool(price), track_batch=True)["id"]
            demo.price[sku] = price
        number = "27ZZZSU0005Z1Z"
        demo.vendors["powder"] = self.proc.create_vendor(*k, "S-005", "Example Coating Supplies", email="powder@supplier.example", gstin_tax_id=number + gstin_check_digit(number),
                                                         payment_terms_days=30, address="Bhosari, Pune", state_code="27")
        bom = self.mfg.create_bom(*k, {"item_id": demo.items[COATED], "base_qty": 20, "lines": [
            {"item_id": demo.items["SA-CASING"], "qty": 20}, {"item_id": demo.items[POWDER], "qty": 3}]}, plant)
        self.mfg.activate_bom(*k, bom["id"], plant)
        for body in (
            {"code": "IQC-POWDER", "name": "Coating powder check", "gate": "incoming", "item_id": demo.items[POWDER], "sample_method": "fixed", "sample_value": 2, "checks": [
                {"name": "Moisture", "kind": "numeric", "unit": "%", "max_value": 0.5, "method": "Moisture balance", "is_critical": True},
                {"name": "Shade matches the approved panel"}, {"name": "Bags sealed and dated"}]},
            {"code": "FQC-COATING", "name": "Coating check", "gate": "final", "item_id": demo.items[COATED], "sample_method": "percent", "sample_value": 10, "checks": [
                {"name": "Coating thickness", "kind": "numeric", "unit": "micron", "target": 75, "min_value": 60, "max_value": 90, "method": "Thickness gauge, three points", "is_critical": True},
                {"name": "Adhesion, cross-cut test", "is_critical": True}, {"name": "No runs, pinholes or bare edges"}]},
        ):
            self.qms.create_template(*k, body, demo.user["owner"])

    def schedule(self) -> None:
        self.on(62, lambda: self.buy_powder("PW-2208", 50, 0.3))
        self.on(48, lambda: self.send_out(30, due_in=10, then=self.first_lot_back))
        self.on(38, self.propose_change)
        self.on(24, lambda: self.send_out(40, due_in=30, then=self.part_back))
        self.on(18, lambda: self.buy_powder("PW-2291", 50, 0.9))
        for ago, centre, machine, minutes, kind, reason in STOPPAGES:
            self.on(ago, lambda c=centre, m=machine, n=minutes, k=kind, r=reason: self.stoppage(c, m, n, k, r))

    def on(self, ago: int, run: Callable[[], Any]) -> None:
        self.at(self.end - dt.timedelta(days=ago), run)

    def after(self, days: int, run: Callable[[], Any]) -> None:
        self.at(dt.date.today() + dt.timedelta(days=days), run)

    def at(self, day: Any, run: Callable[[], Any]) -> None:
        self.demo.on(day + dt.timedelta(days=1) if day.weekday() == 6 else day, run)  # the factory is shut on Sundays

    # ── Powder: one good lot, one rejected ─────────────────────────────────
    def buy_powder(self, batch: str, qty: int, moisture: float) -> None:
        demo = self.demo
        line = {"item_id": demo.items[POWDER], "description": "Epoxy Powder, Blue", "qty": qty, "unit_cost": 260, "tax_rate": 18}
        po = self.proc.create_po(*self.k, demo.vendors["powder"]["id"], [line], actor_id=demo.user["buyer"])
        self.after(3, lambda: self.powder_arrives(po, batch, qty, moisture))

    def powder_arrives(self, po: Dict[str, Any], batch: str, qty: int, moisture: float) -> None:
        demo = self.demo
        grn = self.proc.receive_grn(*self.k, po["id"], demo.main, [{"item_id": demo.items[POWDER], "qty_received": qty, "batch_no": batch}], actor_id=demo.user["stores"])
        good = moisture <= 0.5
        done = self.decide(grn["id"], [f"{moisture}, {moisture + 0.1:.1f}", "pass", "pass" if good else "fail"],
                           {} if good else {"defect": "Powder is damp", "remarks": "Two bags had torn liners. Lumps seen in both samples."})
        if good:
            self.after(2, lambda: demo.pay_bill_later(self.proc.create_3way_matched_bill(*self.k, grn["id"], "POWDER/0417", actor_id=demo.user["accounts"]), 30))
        else:
            self.after(1, lambda: self.corrective_action(done["ncrs"][0]["id"]))

    def decide(self, ref_id: str, values: List[str], extra: Dict[str, Any]) -> Dict[str, Any]:
        """Record results for the inspection that a receipt has just opened."""
        row = next(r for r in self.qms.list_inspections(*self.k, status="pending") if r["ref_id"] == ref_id)
        checks = self.qms.get_inspection(*self.k, row["id"])["checks"]
        results = [{"id": c["id"], ("readings" if c["kind"] == "numeric" else "result"): v} for c, v in zip(checks, values)]
        return self.qms.decide_inspection(*self.k, row["id"], {"checks": results, **extra}, self.demo.user["stores"])

    def corrective_action(self, ncr_id: str) -> None:
        q, k, who = self.qms, self.k, self.demo.user["plant"]
        capa = q.create_capa(*k, {"source_type": "ncr", "source_id": ncr_id, "owner_name": "Lakshmi Iyer", "title": "Damp coating powder from the supplier"}, who)["id"]

        def analyse() -> None:
            q.set_root_cause(*k, capa, {"cause_area": "material", "root_cause": "Our purchase order does not ask for sealed inner liners", "whys": [
                "The powder had taken up moisture", "The bags were open to the air on the way", "The inner liners were thin and had torn", "The supplier changed the packing to save cost", "Our order says nothing about packing"]}, who)
            q.add_capa_action(*k, capa, {"kind": "containment", "description": "Keep the lot on hold and check the older lot again", "owner_name": "Farida Khan"}, who)
            q.add_capa_action(*k, capa, {"description": "Add sealed liners and a moisture limit to the purchase terms for powder"}, who)

        def first_action_done() -> None:
            action = q.get_capa(*k, capa)["actions"][0]["id"]
            q.finish_capa_action(*k, action, {"note": "Lot moved to quarantine. The older lot reads 0.3%, within the limit."}, self.demo.user["stores"])

        self.after(2, analyse)
        self.after(5, first_action_done)

    # ── Job work: casings go out for powder coating ────────────────────────
    def send_out(self, qty: int, due_in: int, then: Callable[[str], None]) -> None:
        demo = self.demo
        if demo.free("SA-CASING") < qty:  # the pump line comes first: try again tomorrow
            self.after(1, lambda: self.send_out(qty, due_in, then))
            return
        order = self.mfg.create_subcontract_order(*self.k, {
            "item_id": demo.items[COATED], "qty": qty, "vendor_id": demo.vendors["coat"]["id"], "rate": COATING_RATE, "due_date": (dt.date.today() + dt.timedelta(days=due_in)).isoformat()}, demo.user["plant"])
        lines = [{"material_id": mat["id"], "qty": mat["qty_required"], "batch_no": "PW-2208" if mat["sku"] == POWDER else None} for mat in order["materials"]]
        self.mfg.send_materials(*self.k, order["id"], {"lines": lines, "vehicle_no": "MH00XX0000"}, demo.user["stores"])
        self.after(8, lambda: then(order["id"]))

    def coated_lot(self, order_id: str, batch: str, good: int, rejected: int, challan: str, readings: str) -> Dict[str, Any]:
        self.mfg.receive_subcontract(*self.k, order_id, {"qty_good": good, "qty_rejected": rejected, "batch_no": batch, "vendor_challan_no": challan}, self.demo.user["stores"])
        return self.decide(order_id, [readings, "pass", "pass"], {})

    def bill(self, order_id: str, number: str) -> Dict[str, Any]:
        made = self.mfg.bill_subcontract(*self.k, order_id, {"vendor_invoice_no": number}, self.demo.user["accounts"])
        self.demo.pay_bill_later(self.demo.fin.get_ap_bill(self.k[0], made["bill_id"]), 15)
        return made

    def first_lot_back(self, order_id: str) -> None:
        lot = self.coated_lot(order_id, "PC-0101", 30, 0, "SPC/311", "74, 78, 71")
        self.qms.issue_certificate(*self.k, lot["id"], {"notes": "Coated by a job worker with powder lot PW-2208."}, self.demo.user["plant"])
        self.bill(order_id, "SPC/B/118")
        self.mfg.close_subcontract(*self.k, order_id, self.demo.user["plant"])

    def part_back(self, order_id: str) -> None:
        """24 good and 1 rejected of 40. The rest is still with the coater, and shows in the reconciliation."""
        self.coated_lot(order_id, "PC-0102", 24, 1, "SPC/342", "69, 73, 77")

    # ── Design change ──────────────────────────────────────────────────────
    def propose_change(self) -> None:
        demo, m, k = self.demo, self.mfg, self.k
        plant, owner = demo.user["plant"], demo.user["owner"]
        bom = next(b for b in m.list_boms(*k) if b["item_id"] == demo.items["FG-PUMP1"] and b["status"] == "active")
        note = m.create_ecn(*k, {"bom_id": bom["id"], "title": "Shorter shaft for the 1HP pump",
                                 "reason": "The shaft is trimmed by 10 mm after assembly. Cutting it at 340 mm saves the trimming and the offcut."}, plant)
        draft = m.get_bom(*k, note["to_bom_id"])
        lines = [{**{f: line[f] for f in ("item_id", "scrap_pct", "operation_seq", "issue_method")},
                  "qty": round(0.34 * draft["base_qty"], 4) if line["item_id"] == demo.items["RM-ROD"] else line["qty"]} for line in draft["lines"]]
        m.update_bom(*k, draft["id"], {"lines": lines}, plant)
        m.submit_ecn(*k, note["id"], plant)
        self.after(2, lambda: m.decide_ecn(*k, note["id"], {"decision": "approved", "comment": "Go ahead from the next batch"}, owner))
        self.after(5, lambda: m.implement_ecn(*k, note["id"], {}, plant))

    # ── Stoppages ──────────────────────────────────────────────────────────
    def stoppage(self, centre: str, machine: Optional[str], minutes: int, kind: str, reason: str) -> None:
        m, k, who = self.mfg, self.k, self.demo.user["plant"]
        place = next(c for c in m.list_work_centers(*k) if c["code"] == centre)
        unit = next((x["id"] for x in m.kiosk_options(*k)["machines"] if x["code"] == machine), None)
        stop = m.start_downtime(*k, {"work_center_id": place["id"], "machine_id": unit, "category": kind, "reason": reason}, who)
        self.demo.clock.now += dt.timedelta(minutes=minutes)
        m.end_downtime(*k, stop["id"], who)
