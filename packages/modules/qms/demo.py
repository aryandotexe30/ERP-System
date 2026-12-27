from __future__ import annotations

import datetime as dt
from typing import Any, Dict


def load_sample_data(svc: Any, tid: str, cid: str, actor: str) -> Dict[str, Any]:
    """Templates, gauges, supplier deliveries, a sales order and a complaint, so the screens have something to show. Uses its own QC- items."""
    inventory, services = svc.inventory, svc.services
    if inventory.get_item(tid, "QC-SHAFT"):
        raise ValueError("The sample data is already loaded")
    with svc.db.transaction(tid):
        svc.setup(tid, cid)
        shaft, casting, resin = (
            inventory.create_item(tid, cid, sku, name, category=category, uom=uom, standard_cost=cost, selling_price=cost * 1.6, track_batch=batch)["id"]
            for sku, name, category, uom, cost, batch in (
                ("QC-SHAFT", "Ground Shaft 20mm", "Bought Out", "PCS", 340, False),
                ("QC-CASTING", "Pump Body Casting", "Bought Out", "PCS", 890, True),
                ("QC-RESIN", "Epoxy Resin", "Raw Material", "KG", 410, True),
            )
        )
        for body in (
            {"code": "IQC-SHAFT", "name": "Ground shaft check", "gate": "incoming", "item_id": shaft, "sample_method": "percent", "sample_value": 10, "checks": [
                {"name": "Diameter", "kind": "numeric", "unit": "mm", "target": 20, "min_value": 19.98, "max_value": 20.02, "method": "Micrometer, three points", "is_critical": True},
                {"name": "Runout", "kind": "numeric", "unit": "mm", "max_value": 0.03, "method": "Dial gauge on V-blocks"},
                {"name": "Surface free of rust and dents"}]},
            {"code": "IQC-CASTING", "name": "Casting check", "gate": "incoming", "item_id": casting, "sample_method": "fixed", "sample_value": 5, "checks": [
                {"name": "Hardness", "kind": "numeric", "unit": "HB", "min_value": 180, "max_value": 230, "method": "Brinell tester", "is_critical": True},
                {"name": "No cracks or blow holes", "is_critical": True, "method": "Dye penetrant"}, {"name": "Supplier test certificate received"}]},
            {"code": "IQC-RAW", "name": "Raw material check", "gate": "incoming", "category": "Raw Material", "checks": [
                {"name": "Grade matches the order"}, {"name": "Packing intact"}]},
            {"code": "IPQC-PRESSURE", "name": "Pressure test", "gate": "in_process", "operation": "Pressure test", "checks": [
                {"name": "Test pressure held", "kind": "numeric", "unit": "bar", "min_value": 6, "method": "Hold for 2 minutes", "is_critical": True}, {"name": "No leaks at the seal", "is_critical": True}]},
            {"code": "PDI-SHAFT", "name": "Shaft dispatch check", "gate": "pre_dispatch", "item_id": shaft, "checks": [
                {"name": "Count matches the order", "is_critical": True}, {"name": "Rust protection applied"}, {"name": "Packing and labels correct"}]},
        ):
            svc.create_template(tid, cid, body, actor)

        today = dt.date.today()
        gauge = {}
        for code, name, reach, ago in (("MIC-01", "Outside Micrometer", "0 to 25 mm", 120), ("BHN-01", "Brinell Hardness Tester", "100 to 450 HB", 345), ("PG-03", "Pressure Gauge", "0 to 16 bar", 400)):
            gauge[code] = svc.create_equipment(tid, cid, {"code": code, "name": name, "measuring_range": reach, "location": "QC room", "interval_days": 365}, actor)["id"]
            svc.record_calibration(tid, cid, gauge[code], {"calibrated_on": (today - dt.timedelta(days=ago)).isoformat(), "result": "passed", "agency": "Outside laboratory"}, actor)

        main = svc._warehouse(tid, cid, None)
        procurement = services.get("procurement")
        if procurement:
            vendor = procurement.create_vendor(tid, cid, "QC-VND", "Shree Forge & Castings")["id"]
            lines = [{"item_id": shaft, "description": "Ground Shaft 20mm", "qty": 200, "unit_cost": 340}, {"item_id": casting, "description": "Pump Body Casting", "qty": 40, "unit_cost": 890}, {"item_id": resin, "description": "Epoxy Resin", "qty": 60, "unit_cost": 410}]
            po = procurement.create_po(tid, cid, vendor, lines, approval_threshold=9999999, actor_id=actor)

            def receive(*rows: Any) -> Dict[str, Dict[str, Any]]:
                grn = procurement.receive_grn(tid, cid, po["id"], main, [{"item_id": i, "qty_received": q, "batch_no": b} for i, q, b in rows], actor_id=actor)
                return {r["item_id"]: svc.get_inspection(tid, cid, r["id"]) for r in svc._rows("qms_inspections", tid, ref_type="grn", ref_id=grn["id"])}

            first = receive((shaft, 120, None), (casting, 20, "HT-4471"))

            def results(insp: Dict[str, Any], *values: Any) -> Any:
                return [{"id": c["id"], ("readings" if c["kind"] == "numeric" else "result"): v} for c, v in zip(insp["checks"], values)]

            svc.decide_inspection(tid, cid, first[shaft]["id"], {
                "checks": results(first[shaft], "20.00, 20.01, 19.99, 20.05", "0.01, 0.02", "pass"), "qty_accepted": 112, "defect": "Diameter oversize",
                "remarks": "Whole lot sorted with a go/no-go gauge. 8 shafts oversize."}, actor)
            readings = results(first[casting], "165, 171, 168, 174, 170", "pass", "fail")
            readings[0]["equipment_id"] = gauge["BHN-01"]
            failed = svc.decide_inspection(tid, cid, first[casting]["id"], {"checks": readings, "defect": "Hardness below specification"}, actor)
            capa = svc.create_capa(tid, cid, {"source_type": "ncr", "source_id": failed["ncrs"][0]["id"], "owner_name": "Purchase head"}, actor)["id"]
            svc.set_root_cause(tid, cid, capa, {"cause_area": "material", "root_cause": "The order does not state a hardness range",
                                                "whys": ["Castings were too soft", "The foundry skipped heat treatment", "The order did not ask for it"]}, actor)
            svc.add_capa_action(tid, cid, capa, {"description": "Add hardness and heat treatment to the purchase specification"}, actor)
            receive((shaft, 80, None), (casting, 20, "HT-4502"), (resin, 40, "ER-0912"))
            passed = receive((resin, 20, "ER-0913"))[resin]
            svc.decide_inspection(tid, cid, passed["id"], {"checks": results(passed, "pass", "pass")}, actor)
            svc.issue_certificate(tid, cid, passed["id"], {}, actor)

        sales = services.get("sales")
        if procurement and sales:
            customer = sales.create_customer(tid, cid, "QC-CUST", "Konkan Pumps Pvt Ltd")["id"]
            sales.create_sales_order(tid, cid, customer, [{"item_id": shaft, "description": "Ground Shaft 20mm", "qty": 50, "unit_price": 545}], warehouse_id=main, actor_id=actor)
            svc.create_complaint(tid, cid, {"customer_id": customer, "subject": "Shafts arrived with rust spots", "item_id": shaft, "qty": 6, "severity": "major",
                                            "received_on": (today - dt.timedelta(days=9)).isoformat(), "description": "Six shafts from the last lot have surface rust."}, actor)
    return {"status": "loaded"}
