from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List

from packages.modules.fleet.common import IST

SAMPLE_REG = "MH14KT7305"


def load_sample_data(svc: Any, tid: str, cid: str, actor: str) -> Dict[str, Any]:
    """Four vehicles with two months of trips, fuel, costs, papers and service, dated back from today."""
    if svc._rows("fleet_vehicles", tid, company_id=cid, reg_no=SAMPLE_REG):
        raise ValueError("The sample data is already loaded")
    now = dt.datetime.now(IST).replace(minute=0, second=0, microsecond=0)

    def day(ago: int) -> str:
        return (now.date() - dt.timedelta(days=ago)).isoformat()

    def clock(ago: int, hour: float) -> str:
        return (dt.datetime.combine(now.date() - dt.timedelta(days=ago), dt.time(), IST) + dt.timedelta(hours=hour)).isoformat()

    with svc.db.transaction(tid):
        svc.setup(tid, cid)
        svc.recharge_fastag(tid, cid, {"amount": 12000, "via": "bank", "happened_on": day(58), "note": "ICICI FASTag"}, actor)

        driver: Dict[str, str] = {}
        for name, phone, licence, klass, left in (
            ("Suresh Pawar", "9822014567", "MH1420110045213", "HMV", 640), ("Imran Shaikh", "9890123478", "MH1220150078341", "LMV-TR", 19),
            ("Ganesh Kamble", "9764412230", "MH1220180012907", "LMV-TR", 1210), ("Prakash Yadav", "9023345561", "MH1420190033658", "LMV-TR", 890),
        ):
            driver[name] = svc.create_driver(tid, cid, {"name": name, "phone": phone, "licence_no": licence, "licence_class": klass, "licence_expires": day(-left)}, actor)["id"]

        customers = [c["id"] for c in svc._customers(tid, cid)]
        sales = svc.services.get("sales")
        if sales and not customers:
            customers = [sales.create_customer(tid, cid, "FL-CUST", "Nashik Agro Traders", state_code="27")["id"]]

        # reg, model, kind, fuel, load, tank, km per unit, rate, opening km, driver, days left on [insurance, fitness, permit, pollution]
        fleet: List[Any] = [
            (SAMPLE_REG, "Eicher Pro 2059", "truck", "diesel", 3500, 100, 8.5, 90.2, 84120, "Suresh Pawar", (212, 305, 640, 96)),
            ("MH12QX4821", "Tata Ace Gold", "mini_truck", "diesel", 750, 30, 18, 90.2, 46310, "Imran Shaikh", (11, 148, 402, 61)),
            ("MH12RN9917", "Mahindra Bolero Pickup", "pickup", "diesel", 1500, 60, 13, 90.2, 61875, "Ganesh Kamble", (128, 77, 515, -3)),
            ("MH14HU2250", "Maruti Eeco Cargo", "van", "cng", 540, 11, 20, 89.5, 28440, "Prakash Yadav", (274, 590, 820, 143)),
        ]
        # vehicle -> trips: days ago, from, to, km out and back, hours, freight, toll, food, goods, kg
        runs: Dict[str, List[Any]] = {
            SAMPLE_REG: [
                (55, "Pune", "Nashik", 424, 13, 14500, 1080, 600, "Pump sets", 2800), (47, "Pune", "Kolhapur", 468, 14, 15800, 1240, 600, "Castings", 3100),
                (38, "Pune", "Aurangabad", 476, 14, 16200, 860, 600, "Motors and valves", 2650), (27, "Pune", "Mumbai", 302, 11, 12000, 1460, 500, "Pump sets", 3000),
                (18, "Pune", "Nashik", 430, 13, 14500, 1080, 600, "Castings", 2950), (8, "Pune", "Solapur", 512, 15, 16800, 980, 700, "Pump sets", 3200),
            ],
            "MH12QX4821": [
                (52, "Pune", "Chakan", 68, 5, 2400, 0, 150, "Valves", 420), (41, "Pune", "Talegaon", 82, 6, 2700, 90, 150, "Spares", 380),
                (30, "Pune", "Satara", 226, 9, 5600, 320, 300, "Motors", 610), (16, "Pune", "Chakan", 70, 5, 2400, 0, 150, "Valves", 450), (6, "Pune", "Shirur", 142, 7, 3900, 130, 200, "Spares", 500),
            ],
            "MH12RN9917": [
                (49, "Pune", "Ahmednagar", 248, 9, 6900, 260, 300, "Pump sets", 1100), (35, "Pune", "Lonavala", 134, 6, 4200, 240, 200, "Pipes", 900),
                (22, "Pune", "Satara", 230, 9, 6400, 320, 300, "Motors", 1250), (9, "Pune", "Ahmednagar", 252, 10, 6900, 260, 300, "Pump sets", 1150),
            ],
            "MH14HU2250": [
                (44, "Pune", "Hinjewadi", 46, 4, 0, 0, 100, "Counter orders", 180), (29, "Pune", "Hadapsar", 38, 4, 0, 0, 100, "Counter orders", 210),
                (13, "Pune", "Chakan", 72, 5, 0, 0, 100, "Counter orders", 160), (4, "Pune", "Hinjewadi", 48, 4, 0, 0, 100, "Counter orders", 190),
            ],
        }
        ids: Dict[str, str] = {}
        for reg, model, kind, fuel, load, tank, normal, rate, opening, name, papers in fleet:
            vid = ids[reg] = svc.create_vehicle(tid, cid, {
                "reg_no": reg, "model": model, "kind": kind, "fuel_type": fuel, "capacity_kg": load, "tank_size": tank, "expected_mileage": normal, "odometer": opening, "odometer_on": day(58)}, actor)["id"]
            svc.assign_driver(tid, cid, vid, {"driver_id": driver[name], "from_date": day(58)}, actor)
            for paper, left in zip(("insurance", "fitness", "permit", "pollution"), papers):
                term = 180 if paper == "pollution" else 365
                svc.add_document(tid, cid, "vehicle", vid, {
                    "kind": paper, "number": f"{paper[:3].upper()}/{reg[-4:]}/{2600 + left % 97}", "issued_on": day(max(0, term - left)), "expires_on": day(-left),
                    "issuer": {"insurance": "New India Assurance", "pollution": "PUC centre, Wakad"}.get(paper, "RTO Pune")}, actor)

            odometer, since = opening, 0
            svc.add_fuel(tid, cid, {"vehicle_id": vid, "filled_on": day(57), "quantity": round(tank * 0.6, 1), "rate": rate, "odometer": opening, "paid_from": "bank", "station": "Indian Oil, Wakad"}, actor)
            for n, (ago, start, end, km, hours, freight, toll, food, goods, kg) in enumerate(runs[reg]):
                trip = svc.create_trip(tid, cid, {
                    "vehicle_id": vid, "origin": start, "destination": end, "planned_start": clock(ago, 6), "planned_end": clock(ago, 6 + hours + 1), "planned_km": km, "goods": goods,
                    "load_kg": kg, "customer_id": customers[n % len(customers)] if customers and freight else None, "freight_amount": freight if customers else 0,
                    "stops": [{"place": end, "party_name": "" if customers and freight else "Several customers"}]}, actor)
                spend = food + 100
                svc.driver_money(tid, cid, driver[name], {"kind": "advance", "amount": spend + 200, "via": "cash", "trip_id": trip["id"], "happened_on": day(ago)}, actor)
                svc.start_trip(tid, cid, trip["id"], {"at": clock(ago, 6.2), "start_odometer": odometer}, actor)
                svc.finish_stop(tid, cid, trip["stops"][0]["id"], {"at": clock(ago, 6.2 + hours / 2), "received_by": "Store in-charge"}, actor)
                odometer, since = odometer + km, since + km
                svc.finish_trip(tid, cid, trip["id"], {"at": clock(ago, 6.2 + hours + (1.5 if n == 1 else 0)), "end_odometer": odometer, "place": start}, actor)
                if toll:
                    svc.add_expense(tid, cid, {"kind": "toll", "amount": toll, "paid_from": "fastag", "trip_id": trip["id"], "spent_on": day(ago)}, actor)
                svc.add_expense(tid, cid, {"kind": "driver_allowance", "amount": food, "paid_from": "driver", "trip_id": trip["id"], "spent_on": day(ago)}, actor)
                svc.add_expense(tid, cid, {"kind": "loading", "amount": 100, "paid_from": "driver", "trip_id": trip["id"], "spent_on": day(ago)}, actor)
                last = n == len(runs[reg]) - 1
                if since / normal > tank * 0.25 or last:
                    drop = 0.72 if last and reg == "MH12RN9917" else (0.97, 1.03, 1.0)[n % 3]
                    svc.add_fuel(tid, cid, {"vehicle_id": vid, "filled_on": day(ago), "quantity": round(since / normal / drop, 1), "rate": rate, "odometer": odometer, "paid_from": "bank", "station": "HP, Chinchwad"}, actor)
                    since = 0
                if not last:
                    svc.settle_trip(tid, cid, trip["id"], {"amount": 200, "via": "cash", "happened_on": day(ago - 1)}, actor)
                    if customers and freight and n < 3:
                        svc.bill_freight(tid, cid, trip["id"], {"gst_rate": "5", "issue_date": day(ago - 1)}, actor)

        truck, ace, pickup, van = ids.values()
        for vid, task, every_km, every_days, ago, run in (
            (truck, "Engine oil and filters", 10000, 180, 120, 9650), (truck, "Greasing", 2500, 0, 20, 900), (ace, "Engine oil and filters", 7500, 180, 90, 4100),
            (pickup, "Engine oil and filters", 10000, 365, 200, 10240), (van, "General service", 10000, 365, 150, 6200),
        ):
            km = svc._get("fleet_vehicles", tid, cid, vid, "Vehicle")["odometer"]
            svc.add_plan(tid, cid, {"vehicle_id": vid, "task": task, "every_km": every_km, "every_days": every_days, "last_done_on": day(ago), "last_done_km": float(km) - run}, actor)
        job = svc.open_job(tid, cid, {"vehicle_id": truck, "kind": "tyres", "problem": "Two rear tyres worn", "opened_on": day(24), "workshop": "Balaji Tyres, Bhosari"}, actor)
        reading = max(float(r["odometer"]) for r in svc._rows("fleet_readings", tid, vehicle_id=truck) if r["day"] <= day(23))
        svc.finish_job(tid, cid, job["id"], {"closed_on": day(23), "work_done": "Replaced both rear tyres and balanced", "odometer": reading, "cost": 24600, "gst_rate": "18", "paid_from": "bank"}, actor)
        svc.open_job(tid, cid, {"vehicle_id": van, "kind": "service", "problem": "Clutch slipping on slopes", "opened_on": day(1), "workshop": "Shree Motors, Pimpri"}, actor)

        # One vehicle out now, and one leaving tomorrow.
        left_at = now - dt.timedelta(hours=3)
        moving = svc.create_trip(tid, cid, {
            "vehicle_id": truck, "origin": "Pune", "destination": "Nashik", "planned_start": left_at.isoformat(), "planned_end": (now + dt.timedelta(hours=9)).isoformat(), "planned_km": 424,
            "goods": "Pump sets", "load_kg": 2900, "customer_id": customers[0] if customers else None, "freight_amount": 14500 if customers else 0,
            "stops": [{"place": "Sinnar MIDC", "party_name": "Godavari Pumps"}, {"place": "Nashik, Ambad", "party_name": "Trimurti Engineers"}]}, actor)
        svc.driver_money(tid, cid, driver["Suresh Pawar"], {"kind": "advance", "amount": 2500, "via": "cash", "trip_id": moving["id"]}, actor)
        svc.start_trip(tid, cid, moving["id"], {"at": left_at.isoformat(), "start_odometer": svc._get("fleet_vehicles", tid, cid, truck, "Vehicle")["odometer"]}, actor)
        svc.log_route(tid, cid, moving["id"], {"at": (left_at + dt.timedelta(hours=1)).isoformat(), "place": "Chakan"}, actor)
        svc.log_route(tid, cid, moving["id"], {"at": (left_at + dt.timedelta(hours=2)).isoformat(), "place": "Narayangaon", "kind": "halt", "note": "Tea and tyre check"}, actor)
        svc.create_trip(tid, cid, {
            "vehicle_id": ace, "origin": "Pune", "destination": "Satara", "planned_start": clock(-1, 7), "planned_end": clock(-1, 17), "planned_km": 226, "goods": "Motors", "load_kg": 580,
            "stops": [{"place": "Satara MIDC", "party_name": "Kaveri Agro Tech"}]}, actor)
    return {"status": "loaded"}
