from __future__ import annotations

"""A year in the life of a small pump and water-treatment service company, so every screen has something to show."""

import base64
import datetime as dt
import math
import secrets
import struct
import zlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

from packages.core.utils import to_decimal
from packages.modules.support_cmms.common import worktime

ITEMS = (
    # sku, name, category, cost, price, opening stock, warranty in months
    ("SV-PUMP5", "Booster Pump 5 HP", "Finished Goods", 21500, 32000, 4, 12),
    ("SV-RO500", "RO Plant 500 LPH", "Finished Goods", 58000, 86000, 2, 12),
    ("SV-COMP10", "Screw Compressor 10 HP", "Finished Goods", 142000, 198000, 1, 24),
    ("SV-SEAL", "Mechanical Seal 25mm", "Spares", 420, 850, 40, 0),
    ("SV-BEARING", "Ball Bearing 6205", "Spares", 185, 360, 60, 0),
    ("SV-FILTER", "RO Filter Cartridge Set", "Spares", 640, 1250, 30, 0),
    ("SV-BELT", "Drive Belt B-52", "Spares", 310, 620, 20, 0),
    ("SV-OIL", "Compressor Oil 5 Litre", "Spares", 1450, 2300, 12, 0),
)
HSN = {"SV-PUMP5": "8413", "SV-RO500": "8421", "SV-COMP10": "8414", "SV-SEAL": "8484", "SV-BEARING": "8482", "SV-FILTER": "8421", "SV-BELT": "4010", "SV-OIL": "2710"}
CUSTOMERS = (
    # The phone numbers start with 5, so they can never reach a real mobile.
    ("SV-HOTEL", "Sahyadri Hotels Pvt Ltd", "27", "5550100101"),
    ("SV-DAIRY", "Deccan Dairy Products", "29", "5550100202"),
    ("SV-CHS", "Greenfield Apartments CHS", "27", "5550100303"),
    ("SV-AGRO", "Nashik Agro Foods", "27", "5550100404"),
)


def signature(seed: int) -> str:
    """A scribble as a PNG data address, for the sample service reports."""
    width, height = 360, 120
    rows = [bytearray(b"\xff" * width) for _ in range(height)]
    for step in range(6000):
        t = step / 6000
        x = 30 + 290 * t + 14 * math.sin(t * 40 + seed)
        y = 60 + 32 * math.sin(t * (22 + seed)) * (1 - t * 0.6) + 8 * math.cos(t * 55)
        for dx in (0, 1):
            for dy in (0, 1, 2):
                rows[int(y) + dy][int(x) + dx] = 25
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))  # noqa: E731
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + bytes(r) for r in rows))) + chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


class _Story:
    """Runs the module's own operations at chosen moments in the past."""

    def __init__(self, svc: Any, tid: str, cid: str, actor: str) -> None:
        self.svc = type(svc)(svc.services)  # its clock can be moved without touching the live service
        self.svc.now = lambda: worktime.stamp(self.clock)
        self.svc.today = lambda: self.clock.astimezone(worktime.IST).date().isoformat()
        self.tid, self.cid, self.actor = tid, cid, actor
        self.live = svc
        self.clock = self.real()
        self.items: Dict[str, str] = {}
        self.signed = 0

    def real(self) -> dt.datetime:
        return worktime.parse(self.live.now())

    def at(self, days_ago: int, time: str = "10:00") -> str:
        """Move the clock. A Sunday becomes the Monday after it, and nothing happens later than now."""
        real = self.real()
        day = real.astimezone(worktime.IST).date() - dt.timedelta(days=days_ago)
        if days_ago and day.isoweekday() == 7:
            day += dt.timedelta(days=1)
        self.clock = min(real, dt.datetime.combine(day, dt.time.fromisoformat(time), worktime.IST))
        return day.isoformat()

    def later(self, minutes: int) -> None:
        self.clock = min(self.clock + dt.timedelta(minutes=minutes), self.real())

    def do(self, action: str, *args: Any) -> Any:
        return getattr(self.svc, action)(self.tid, self.cid, *args, self.actor)

    def work(self, job_id: str, minutes: int, done: str, signed_by: str = "", cause: str = "", parts: Sequence[Tuple[str, float]] = (), **more: Any) -> Dict[str, Any]:
        """Arrive, use the parts, do the checks and finish."""
        self.do("check_in", job_id, {})
        for sku, qty in parts:
            self.do("issue_part", job_id, {"item_id": self.items[sku], "qty": qty})
        self.later(minutes)
        job = self.svc.get_job(self.tid, self.cid, job_id)
        checks = more.pop("checks", None) or [{"result": "ok"} for _ in job["checklist"]]
        body = {"work_done": done, "cause": cause, "checklist": checks, "labour_minutes": minutes, **more}
        if signed_by:
            self.signed += 1
            body.update(signed_by=signed_by, signature=signature(self.signed))
        return self.do("complete_job", job_id, body)

    def close(self, job_id: str, bill: bool = False) -> None:
        self.later(90)
        job = self.do("close_job", job_id, {"bill": bill})
        if bill:
            self.pay(job["customer_id"], job["invoice_id"])

    def pay(self, customer_id: str, invoice_id: str) -> None:
        """The customer pays after 12 days. A bill younger than that stays open."""
        invoice = self.svc.finance.get_ar_invoice(self.tid, invoice_id)
        paid_on = worktime.add_days(invoice["issue_date"][:10], 12)
        if paid_on <= worktime.today():
            self.svc.finance.record_payment(self.tid, self.cid, "inbound", "customer", customer_id, float(to_decimal(invoice["grand_total"])), invoice_id=invoice_id, payment_date=paid_on, actor_id=self.actor)


def _people(svc: Any, tid: str, actor: str) -> List[str]:
    """Two technicians and a helpdesk agent. Nobody knows their passwords: an administrator sets one to sign in as them."""
    ids = []
    for name, role in (("Ravi Shinde", "ServiceTechnician"), ("Imran Shaikh", "ServiceTechnician"), ("Priya Nair", "SupportAgent")):
        email = f"{name.lower().replace(' ', '.')}@example.com"
        known = next((u["id"] for u in svc.auth.list_users(tid) if u["email"] == email), None)
        try:
            ids.append(known or svc.auth.create_user(tid, email, name, secrets.token_urlsafe(24), roles=[role], department="Service", must_change_password=True)["id"])
        except ValueError:  # the plan has no room for more users
            ids.append(actor)
    return ids


def _stock(story: _Story) -> None:
    svc, tid, cid = story.svc, story.tid, story.cid
    main, opening = svc._store_of(tid, cid, "")["id"], to_decimal(0)
    for sku, name, category, cost, price, stock, months in ITEMS:
        item = svc.inventory.create_item(tid, cid, sku, name, category=category, uom="PCS", standard_cost=cost, selling_price=price, hsn_sac=HSN[sku])
        story.items[sku] = item["id"]
        entry = svc.inventory.record_stock_movement(tid, cid, item["id"], main, stock, unit_cost=cost, movement_type="opening", ref_type="cmms_sample_data", ref_id="opening", actor_id=story.actor)
        opening += to_decimal(entry["total_value"])
        if months:
            story.do("set_warranty_term", {"item_id": item["id"], "months": months})
    svc.finance.ensure_default_coa(tid, cid)
    lines = [{"account_code": "1200", "debit": float(opening), "credit": 0}, {"account_code": "3000", "debit": 0, "credit": float(opening)}]
    svc.finance.post_journal_entry(tid, cid, lines, "Opening stock for service sample data", ref_type="cmms_sample_data", ref_id="opening", actor_id=story.actor)


def load_sample_data(svc: Any, tid: str, cid: str, actor: str) -> Dict[str, Any]:
    """Uses its own SV- items and customers, so it never touches the company's own records."""
    sales = svc.services.get("sales")
    if not sales:
        raise ValueError("The sample data needs the Sales module for its customers")
    if svc.inventory.get_item(tid, "SV-PUMP5"):
        raise ValueError("The sample data is already loaded")
    with svc.db.transaction(tid):
        svc.setup(tid, cid)
        if not svc.settings(tid, cid)["labour_charge_rate"]:
            svc.save_settings(tid, cid, {"labour_charge_rate": 600, "visit_charge": 350, "labour_cost_rate": 180}, actor)
        ravi, imran, priya = _people(svc, tid, actor)
        story = _Story(svc, tid, cid, actor)
        _stock(story)
        hotel, dairy, chs, agro = (sales.create_customer(tid, cid, code, name, f"service@{code[3:].lower()}.example.com", phone, "", state)["id"] for code, name, state, phone in CUSTOMERS)
        _tell(story, {"hotel": hotel, "dairy": dairy, "chs": chs, "agro": agro}, {"ravi": ravi, "imran": imran, "priya": priya})
    svc.run_checks(tid, cid)
    return {"status": "loaded"}


def _tell(story: _Story, customer: Dict[str, str], person: Dict[str, str]) -> None:
    do, at = story.do, story.at
    ravi, imran, priya = person["ravi"], person["imran"], person["priya"]

    def unit(sku: str, who: str, installed: int, serials: str, contact: str, site: str, name: str = "") -> str:
        on = at(installed)
        return do("create_assets", {"kind": "customer", "item_id": story.items[sku], "name": name, "customer_id": customer[who], "installed_on": on, "serial_nos": serials, "contact_name": contact, "site_address": site})["id"]

    def ticket(days: int, time: str, subject: str, asset: Optional[str], channel: str, priority: str = "normal", category: str = "breakdown", details: str = "", **more: Any) -> str:
        at(days, time)
        return do("create_ticket", {"subject": subject, "asset_id": asset, "channel": channel, "priority": priority, "category": category, "description": details, "assigned_to": priya, **more})["id"]

    def visits(contract: Dict[str, Any], days: int, by: str, signed: str, last: bool = False) -> None:
        """The planned visit to every unit of a contract."""
        for n, plan in enumerate(p for p in contract["plans"]):
            at(days, f"{11 + 2 * n}:00")
            job = do("start_plan_now", plan["id"])
            do("assign_job", job["id"], {"assigned_to": by})
            story.work(job["id"], 55 + 10 * n, "Cleaned, greased and test run. Working normally.", signed)
            if not last:
                story.close(job["id"])

    # ── What was sold, and who has a contract ──────────────────────────────
    ro_chs = unit("SV-RO500", "chs", 520, "RO5-1107", "Meera Joshi", "Greenfield Apartments, Baner, Pune")
    pump_1 = unit("SV-PUMP5", "hotel", 760, "BP5-2204", "Anil Kulkarni", "Sahyadri Hotel, FC Road, Pune", "Booster Pump, main block")
    pump_2 = unit("SV-PUMP5", "hotel", 758, "BP5-2205", "Anil Kulkarni", "Sahyadri Hotel, FC Road, Pune", "Booster Pump, annexe")
    start = at(338)
    hotel_amc = do("create_contract", {"customer_id": customer["hotel"], "coverage": "comprehensive", "start_on": start, "value": 48000, "bill_months": 3, "visits_per_year": 4,
                                       "checklist": ["Clean strainer", "Check seal for leaks", "Grease bearings", "Note running current"], "asset_ids": [pump_1, pump_2]})
    hotel_amc = do("activate_contract", hotel_amc["id"])
    press = do("create_assets", {"kind": "plant", "name": "Hydraulic Press 60T", "installed_on": at(330), "is_critical": True, "site_address": "Workshop, bay 1"})["id"]
    air = do("create_assets", {"kind": "plant", "name": "Workshop Air Compressor", "installed_on": at(330), "is_critical": True, "site_address": "Workshop, utility room"})["id"]
    hours = do("create_point", press, {"name": "Hours run", "unit": "hours", "kind": "meter"})["points"][0]["id"]
    heat = do("create_point", air, {"name": "Bearing temperature", "unit": "°C", "kind": "condition", "max_value": 80, "horizon_days": 21})["points"][0]["id"]

    do("bill_contract", hotel_amc["bills"][0]["id"])
    visits(hotel_amc, 295, ravi, "Anil Kulkarni")
    at(246)
    do("bill_contract", hotel_amc["bills"][1]["id"])
    visits(hotel_amc, 204, ravi, "Anil Kulkarni")
    do("bill_contract", hotel_amc["bills"][2]["id"])
    comp = unit("SV-COMP10", "dairy", 160, "SC10-0418", "Suresh Patil", "Deccan Dairy, Belagavi")
    visits(hotel_amc, 112, imran, "Anil Kulkarni")
    ro_agro = unit("SV-RO500", "agro", 470, "RO5-1016", "Kavita More", "Nashik Agro Foods, Satpur MIDC", "RO Plant, packing line")
    start = at(93)
    agro_amc = do("activate_contract", do("create_contract", {
        "customer_id": customer["agro"], "coverage": "labour_only", "start_on": start, "value": 24000, "bill_months": 3, "visits_per_year": 4, "checklist": ["Test water quality", "Check pump pressure", "Clean housing"], "asset_ids": [ro_agro]})["id"])
    do("bill_contract", agro_amc["bills"][0]["id"])
    at(64)
    do("bill_contract", hotel_amc["bills"][3]["id"])
    for contract in (hotel_amc, agro_amc):
        now = story.svc.get_contract(story.tid, story.cid, contract["id"])
        for bill in now["bills"]:
            if bill["status"] == "billed":
                story.pay(contract["customer_id"], bill["invoice_id"])

    # ── Problems solved in the last three months ───────────────────────────
    def solved(days: int, time: str, subject: str, asset: str, by: str, minutes: int, done: str, signed: str, rating: int, channel: str = "phone", priority: str = "normal", cause: str = "", parts: Sequence[Tuple[str, float]] = (), bill: bool = False, wait: int = 1, stopped: bool = True) -> str:
        t = ticket(days, time, subject, asset, channel, priority)
        story.later(35)
        do("reply", t, {"body": "Thank you for telling us. A technician will visit and call you before arriving."})
        job = do("create_job", {"ticket_id": t, "is_stopped": stopped, "assigned_to": by})
        at(days - wait, "16:30")
        story.work(job["id"], minutes, done, signed, cause, parts)
        story.close(job["id"], bill)
        do("close_ticket", t, {"rating": rating})
        return t

    solved(86, "12:10", "Pump trips after two minutes", pump_1, ravi, 95, "Replaced both bearings and balanced the load.", "Anil Kulkarni", 5, priority="high", cause="Worn bearings", parts=(("SV-BEARING", 2),))
    leak = solved(71, "10:20", "Water leaking from the pump shaft", pump_2, ravi, 80, "Fitted a new mechanical seal and tested for 20 minutes. No leak.", "Anil Kulkarni", 5, priority="high", cause="Seal worn by dry running", parts=(("SV-SEAL", 1),))
    solved(58, "15:40", "RO water flow is very low", ro_chs, imran, 70, "Changed the filter set and flushed the membrane.", "Meera Joshi", 4, channel="chat", cause="Filters choked", parts=(("SV-FILTER", 1),), bill=True, wait=2, stopped=False)
    visits(agro_amc, 50, imran, "Kavita More")
    solved(44, "09:50", "Compressor stops with high temperature alarm", comp, imran, 150, "Topped up oil, cleaned the cooler and reset the alarm.", "Suresh Patil", 4, channel="email", priority="urgent", cause="Cooler blocked with dust", parts=(("SV-OIL", 1),))
    solved(33, "11:30", "Loud noise from annexe pump", pump_2, imran, 60, "Tightened the base bolts and replaced one bearing.", "Anil Kulkarni", 3, cause="Loose base bolts", parts=(("SV-BEARING", 1),), stopped=False)
    solved(19, "14:05", "RO plant does not start", ro_agro, ravi, 85, "Replaced the drive belt and cleaned the contactor.", "Kavita More", 5, priority="high", cause="Broken belt", parts=(("SV-BELT", 1),), bill=True)
    question = ticket(12, "16:20", "How often should filters be changed?", ro_chs, "portal", "low", "question")
    story.later(50)
    do("resolve_ticket", question, {"resolution": "Every 3 months, or sooner when the flow drops by a fifth."})
    do("close_ticket", question, {"rating": 5})
    visits(hotel_amc, 20, ravi, "Anil Kulkarni")

    for title, body, sku, words, source in (
        ("Water leaking from the pump shaft", "1. Switch off and close both valves.\n2. Remove the coupling guard and check the seal faces.\n3. Fit a new mechanical seal 25mm. Never touch the faces with bare hands.\n4. Fill with water before starting. Dry running ruins a new seal in minutes.", "SV-PUMP5", "drip, seal, leakage", leak),
        ("RO water flow is low", "1. Read the pressure before and after the filters.\n2. A drop above 1 bar means the filter set is choked. Change it.\n3. Flush for 10 minutes.\n4. If the flow is still low, the membrane needs cleaning.", "SV-RO500", "pressure, filter, slow", None),
        ("Compressor stops with a temperature alarm", "1. Let it cool for 20 minutes.\n2. Check the oil level.\n3. Blow the cooler clean from inside to outside.\n4. Reset the alarm and watch the temperature for 15 minutes.", "SV-COMP10", "hot, overheating, trip", None),
    ):
        article = do("save_article", None, {"title": title, "body": body, "keywords": words, "item_id": story.items[sku], "ticket_id": source})
        do("article_helped", article["id"])

    # ── The company's own machines ─────────────────────────────────────────
    at(62)
    do("create_plan", {"name": "500 hour service: oil, filter and hoses", "asset_id": press, "every_n": 0, "point_id": hours, "every_reading": 500, "next_due_reading": 2600, "lead_days": 5, "est_minutes": 120, "assigned_to": ravi, "checklist": ["Change hydraulic oil filter", "Check hoses for cracks", "Test the safety guard"]})
    do("create_plan", {"name": "Monthly belt and drain check", "asset_id": air, "every_n": 1, "every_unit": "months", "next_due_on": worktime.add_days(worktime.today(), 9), "lead_days": 3, "est_minutes": 30, "checklist": ["Drain water from the tank", "Check belt tension", "Listen for leaks"]})
    for days, value in ((60, 2010), (46, 2125), (32, 2243), (18, 2360), (4, 2478)):
        at(days, "09:35")
        do("add_reading", hours, {"value": value})
    at(27, "10:40")
    stop = do("create_job", {"asset_id": press, "title": "Press loses pressure under load", "kind": "breakdown", "is_stopped": True, "assigned_to": imran, "priority": "high"})
    at(26, "12:00")
    story.work(stop["id"], 210, "Replaced the main cylinder seal and bled the system.", cause="Cylinder seal worn", parts=(("SV-SEAL", 1),))
    story.close(stop["id"])
    for days, value in ((35, 61), (28, 63.5), (21, 65), (14, 68), (7, 70.5), (1, 73)):
        at(days, "09:45")
        do("add_reading", heat, {"value": value})

    # ── What is open now ───────────────────────────────────────────────────
    at(5, "12:00")
    do("create_contract", {"customer_id": customer["chs"], "coverage": "comprehensive", "start_on": worktime.add_days(worktime.today(), 3), "value": 18000, "bill_months": 12, "visits_per_year": 4, "asset_ids": [ro_chs], "notes": "Offered after the filter change. Waiting for the committee."})
    asked = ticket(4, "11:00", "Please quote for a second RO plant", None, "email", "low", "other", customer_id=customer["chs"], contact_name="Meera Joshi", contact_email="service@chs.example.com")
    story.later(120)
    do("reply", asked, {"body": "Which flow do you need, and is there space beside the present plant?", "wait": True})
    late = ticket(3, "10:15", "Pump in main block not building pressure", pump_1, "phone", "high", details="Guests on the third floor get no water in the morning.")
    story.later(40)
    do("reply", late, {"body": "Our technician will come with the parts. Please keep the second pump running until then."})
    at(2, "17:00")
    do("create_job", {"ticket_id": late, "is_stopped": True, "assigned_to": ravi, "scheduled_on": worktime.today(), "scheduled_time": "11:00", "est_minutes": 90})
    ticket(1, "16:45", "Oil marks under the compressor", comp, "portal", "normal", details="Small oil patch under the machine since Friday. It still runs.")
    done = ticket(2, "10:30", "Bad taste in RO water", ro_agro, "chat", "normal", "service")
    job = do("create_job", {"ticket_id": done, "assigned_to": imran})
    at(1, "12:30")
    story.work(job["id"], 65, "Changed the filter set and disinfected the tank. Water tested at 60 TDS.", "Kavita More", "Old filters", (("SV-FILTER", 1),))
    at(1, "15:00")
    do("create_job", {"asset_id": comp, "title": "Install remote temperature display", "kind": "installation", "est_minutes": 120, "scheduled_on": worktime.add_days(worktime.today(), 1), "scheduled_time": "10:30", "assigned_to": imran})
