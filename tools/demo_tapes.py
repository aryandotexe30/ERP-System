"""Build a second demo company: an invented maker of adhesive tapes with 26 months of trading, for testing the stock planner.

    python3 -m tools.demo_tapes
    python3 erp_cli.py serve --db ./data/demo/tapes.db --port 8092 --host 127.0.0.1

Film is coated into jumbo rolls, and jumbo rolls are slit into tapes. The hard cases a planner must handle are planted on purpose, and
ANSWERS holds what the right answer is, worked out by hand. It never writes to a database that already exists. Every name is made up.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from tools.demo_company import PASSWORD, PEOPLE, Clock, Demo, gstin
from tools.demo_leads import add_leads

MONTHS = 26
FILM_DAYS = 180

ANSWERS = {
    "stock": ["FG-CLR48", "FG-BRN48", "FG-CLR72", "FG-MSK24", "FG-DST24", "FG-CLR24"],
    "order": ["FG-HTP25", "FG-BRN72"],          # bought in 3 and in 6 of the last 12 months
    "became_stock": "FG-CLR24",                 # every third month at first, every month for the last 14
    "became_order": "FG-BRN72",                 # every month for the first year, then every second month
    "film_days": FILM_DAYS + 4 + 3,             # imported film, coating, slitting
    "large_order": {"qty": 2000, "others": 100, "months": 20},  # everyone else buys 100 a month
    "stopped": "Devanti Traders",               # nothing for four months after buying every month
    "seasonal": "Rangsutra Paint Stores",       # August to November, before Diwali
    "growing": "Vastrika Packaging Mart",
    "leaving_stock": "FG-CLR72",                # sold in 10 of 12 months, but missed two of the last three
    "says_too_much": ("Kirtavan Cartons", 0.8),  # buys 80% of its own forecast
}

CUSTOMERS = [  # key, name, state, town, credit limit, days agreed, days late
    ("mart", "Vastrika Packaging Mart", "27", "Bhiwandi, Thane", 2500000, 30, 5), ("carton", "Kirtavan Cartons", "27", "Chakan, Pune", 2500000, 30, 9),
    ("online", "Omkalpa Online Retail", "29", "Bommasandra, Bengaluru", 0, 30, 60),  # agrees 30 days and pays in 90
    ("shops", "Sulekhya Stationers", "27", "Budhwar Peth, Pune", 600000, 30, 3), ("auto", "Autovani Body Works", "27", "Bhosari, Pune", 300000, 45, 6),
    ("paint", "Rangsutra Paint Stores", "24", "Maninagar, Ahmedabad", 400000, 30, 12), ("circuit", "Circuvani Electronics", "29", "Peenya, Bengaluru", 400000, 45, 0),
    ("export", "Meghnika Exports", "24", "Vatva, Ahmedabad", 0, 30, 20), ("gone", "Devanti Traders", "27", "Nashik", 300000, 30, 8), ("new", "Navyodaya Kirana Supply", "27", "Satara", 100000, 15, 2),
]
ITEMS = [  # code, name, group, unit, HSN, cost, price, sold
    ("RM-BOPP", "BOPP Film 23 micron", "Raw material", "KG", "3920", 150, 0), ("RM-ACR", "Acrylic Adhesive Emulsion", "Raw material", "KG", "3506", 85, 0), ("RM-PIG", "Brown Pigment", "Raw material", "KG", "3206", 320, 0),
    ("RM-CREPE", "Crepe Paper", "Raw material", "KG", "4808", 180, 0), ("RM-RUB", "Rubber Adhesive", "Raw material", "KG", "3506", 160, 0), ("RM-TISSUE", "Tissue and Release Liner", "Raw material", "KG", "4811", 210, 0),
    ("RM-PET", "Polyester Film 25 micron, imported", "Raw material", "KG", "3920", 420, 0), ("RM-SIL", "Silicone Adhesive", "Raw material", "KG", "3506", 1400, 0),
    ("PK-CORE", "Paper Core 3 inch", "Packing", "PCS", "4822", 1.6, 0), ("PK-BOX", "Carton for 72 rolls", "Packing", "PCS", "4819", 42, 0),
    ("JR-CLR", "Jumbo Roll, Clear", "Jumbo rolls", "SQM", "3919", 0, 0), ("JR-BRN", "Jumbo Roll, Brown", "Jumbo rolls", "SQM", "3919", 0, 0), ("JR-MSK", "Jumbo Roll, Masking", "Jumbo rolls", "SQM", "4811", 0, 0),
    ("JR-DST", "Jumbo Roll, Double-sided", "Jumbo rolls", "SQM", "4811", 0, 0), ("JR-HTP", "Jumbo Roll, High-temperature", "Jumbo rolls", "SQM", "3919", 0, 0),
    ("FG-CLR48", "Clear Packing Tape 48mm x 65m", "Tapes", "ROLL", "3919", 0, 38), ("FG-BRN48", "Brown Packing Tape 48mm x 65m", "Tapes", "ROLL", "3919", 0, 40), ("FG-CLR72", "Clear Packing Tape 72mm x 65m", "Tapes", "ROLL", "3919", 0, 58),
    ("FG-MSK24", "Masking Tape 24mm x 20m", "Tapes", "ROLL", "4811", 0, 15), ("FG-DST24", "Double-sided Tape 24mm x 25m", "Tapes", "ROLL", "4811", 0, 28), ("FG-HTP25", "High-temperature Tape 25mm x 33m", "Tapes", "ROLL", "3919", 0, 165),
    ("FG-CLR24", "Clear Tape 24mm x 65m", "Tapes", "ROLL", "3919", 0, 21), ("FG-BRN72", "Brown Packing Tape 72mm x 65m", "Tapes", "ROLL", "3919", 0, 61),
]
COATING = {  # jumbo: family, and kilograms for a square metre
    "JR-CLR": ("Clear", {"RM-BOPP": 0.021, "RM-ACR": 0.04}), "JR-BRN": ("Brown", {"RM-BOPP": 0.021, "RM-ACR": 0.04, "RM-PIG": 0.001}), "JR-MSK": ("Masking", {"RM-CREPE": 0.035, "RM-RUB": 0.03}),
    "JR-DST": ("Double-sided", {"RM-TISSUE": 0.06, "RM-ACR": 0.08}), "JR-HTP": ("High-temperature", {"RM-PET": 0.035, "RM-SIL": 0.03}),
}
SLITTING = {"FG-CLR48": ("JR-CLR", 3.12), "FG-BRN48": ("JR-BRN", 3.12), "FG-CLR72": ("JR-CLR", 4.68), "FG-MSK24": ("JR-MSK", 0.48), "FG-DST24": ("JR-DST", 0.6), "FG-HTP25": ("JR-HTP", 0.825),
            "FG-CLR24": ("JR-CLR", 1.56), "FG-BRN72": ("JR-BRN", 4.68)}
SUPPLIERS = {  # key: name, state, town, days to pay, advance %, days to come, what they sell
    "film": ("Filmora Polyfilms", "24", "Halol, Gujarat", 30, 0, 18, ("RM-BOPP",)), "glue": ("Chipkavan Adhesives", "27", "Tarapur, Palghar", 30, 0, 9, ("RM-ACR", "RM-RUB", "RM-PIG")),
    "paper": ("Kagazvan Speciality Papers", "33", "Erode, Tamil Nadu", 45, 0, 40, ("RM-CREPE", "RM-TISSUE")), "import": ("Polyestar Imports", "27", "Nhava Sheva", 0, 50, FILM_DAYS, ("RM-PET",)),
    "silicone": ("Silvanya Chemicals", "24", "Ankleshwar, Gujarat", 15, 0, 45, ("RM-SIL",)), "core": ("Nalikaya Paper Tubes", "27", "Chakan, Pune", 30, 0, 6, ("PK-CORE", "PK-BOX")),
}

STAFF = [  # name, work, team, login, machines they can run
    ("Meera Kulkarni", "Plant head", "Production", "plant", ()), ("Prakash Jadhav", "Coating operator", "Production", "", ("COAT",)), ("Ganesh Pawar", "Machine operator", "Production", "", ("COAT", "SLIT")),
    ("Shabnam Mulla", "Slitting operator", "Production", "", ("SLIT",)), ("Farida Khan", "Store keeper", "Stores", "stores", ()), ("Lakshmi Iyer", "Buyer", "Purchase", "buyer", ()),
    ("Kavita Rao", "Accountant", "Accounts", "accounts", ()), ("Nikhil Joshi", "Sales executive", "Sales", "sales", ()),
]


def wanted(rng: Any, n: int, month: int, left: int) -> List[Tuple[str, str, int]]:
    """What each customer orders in month `n` of the history. `left` full months follow it before today, -1 for the month that is still running."""
    def about(level: float, noise: float = 0.07) -> int:
        return max(1, round(level * rng.uniform(1 - noise, 1 + noise)))
    rows = [
        ("mart", "FG-CLR48", about(8000 + 260 * n, 0.04)), ("carton", "FG-CLR48", about(7200)), ("carton", "FG-BRN48", 4800), ("shops", "FG-CLR48", about(4200 - 90 * n)),
        ("online", "FG-BRN48", about(12000, 0.1)), ("auto", "FG-MSK24", about(2600)), ("auto", "FG-DST24", 60), ("shops", "FG-DST24", 40),
    ]
    if left not in (0, 2, 12, 19):  # bought less and less often, so it is close to leaving the stocked products
        rows.append(("mart", "FG-CLR72", about(1300, 0.12)))
    if month in (8, 9, 10, 11):
        rows.append(("paint", "FG-MSK24", about({8: 4200, 9: 8200, 10: 9000, 11: 3300}[month], 0.05)))
    if left >= 4:
        rows.append(("gone", "FG-CLR48", about(2100)))
    if left < 2:
        rows.append(("new", "FG-CLR48", about(600)))
    if left < 14 or left % 3 == 0:
        rows.append(("shops", "FG-CLR24", 480))
    if left >= 14 or left % 2 == 0:
        rows.append(("carton", "FG-BRN72", 360))
    if left in (10, 6, 1, 14, 19):
        rows.append(("circuit", "FG-HTP25", about(40, 0.3)))
    if left == 15:
        rows.append(("export", "FG-DST24", 1500))
    return rows


class Tapes(Demo):
    """Uses the pump maker's way of receiving, billing and paying, with its own goods, people and events."""

    def company(self) -> None:
        app, k = self.app, self.k
        app.auth.ensure_system_roles(self.tid)
        self.mfg.setup(*k)
        self.qms.setup(*k)
        roles = {row["name"] for row in app.auth.list_roles(self.tid)}
        self.user = {key: app.auth.create_user(self.tid, email.replace("navrang", "chipkavi"), name, PASSWORD, roles=[role], department=team)["id"] for key, email, name, role, team, _ in PEOPLE if role in roles}
        app.services["documents"].update_profile(*k, {
            "name": "Chipkavi Tapes (Demo)", "legal_name": "Chipkavi Tapes (Demo Company)", "gstin": gstin("27", "CT", 1), "line1": "Plot 00, Chipkavi Estate", "line2": "Chakan", "city": "Pune", "pincode": "410501",
            "phone": "00000 00000", "email": "accounts@chipkavi.example", "bank_name": "Sample Bank", "bank_account_name": "Chipkavi Tapes (Demo Company)", "bank_account_no": "000000000000", "bank_ifsc": "SMPL0000000",
            "signatory_name": "Anand Rane", "invoice_terms": "Interest at 18% a year is charged on late payment.",
        }, self.user["owner"])
        app.licensing.issue_license(self.tid, ["*"], max_users=25, days_valid=365 * 4, customer_name="Chipkavi Tapes (Demo)")
        self.fin.ensure_default_coa(*k)
        self.main = self.inv.ensure_default_warehouses(*k)["MAIN"]["id"]
        self.fin.post_journal_entry(*k, [{"account_code": "1010", "debit": 9000000, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": 9000000}], description="Opening bank balance", ref_type="opening", actor_id=self.user["owner"])

    def catalogue(self) -> None:
        opening = {"RM-BOPP": 5500, "RM-ACR": 9000, "RM-PIG": 180, "RM-CREPE": 180, "RM-RUB": 100, "RM-TISSUE": 90, "RM-PET": 12, "RM-SIL": 10, "PK-CORE": 60000, "PK-BOX": 900}
        self.cost = {sku: cost for sku, _, _, _, _, cost, _ in ITEMS}
        days = {sku: s[5] for s in SUPPLIERS.values() for sku in s[6]}
        for sku, name, group, unit, hsn, cost, price in ITEMS:
            self.items[sku] = self.inv.create_item(*self.k, sku, name, category=group, uom=unit, hsn_sac=hsn, standard_cost=cost, selling_price=price, tax_rate=18, can_be_sold=price > 0, lead_time_days=days.get(sku, 7))["id"]
            self.price[sku] = price
            if opening.get(sku):
                self.inv.record_manual_movement(*self.k, self.items[sku], self.main, opening[sku], unit_cost=cost, movement_type="opening", actor_id=self.user["stores"])
        self.buyers = {key: self.sales.create_customer(*self.k, f"C-{i:03d}", name, email=f"{key}@customer.example", gstin=gstin(state, "CU", i), state_code=state, credit_limit=limit, billing_address=town, payment_terms_days=terms) | {"delay": late}
                       for i, (key, name, state, town, limit, terms, late) in enumerate(CUSTOMERS, 1)}
        self.vendors = {key: self.proc.create_vendor(*self.k, f"S-{i:03d}", name, email=f"{key}@supplier.example", gstin_tax_id=gstin(state, "SU", i), payment_terms_days=terms, address=town, state_code=state, advance_pct=advance)
                        for i, (key, (name, state, town, terms, advance, _, _)) in enumerate(SUPPLIERS.items(), 1)}

    def factory(self) -> None:
        m, k, who = self.mfg, self.k, self.user["owner"]
        shift = m.create_shift(*k, {"code": "GEN", "name": "General shift", "start_time": "08:00", "end_time": "16:30", "break_minutes": 30}, who)["id"]
        coat, slit = (m.create_work_center(*k, {"code": code, "name": name, "center_type": "machine", "labour_rate": labour, "machine_rate": machine, "overhead_rate": 60, "efficiency_pct": 85, "shift_ids": [shift]}, who)["id"]
                      for code, name, labour, machine in (("COAT", "Coating Line", 180, 420), ("SLIT", "Slitting and Packing", 160, 140)))
        for wc, code, name in ((coat, "COAT-1", "Coating Line 1"), (slit, "SLIT-1", "Slitting Machine 1")):
            m.create_machine(*k, {"work_center_id": wc, "code": code, "name": name}, who)
        coating = m.create_routing(*k, {"code": "RT-COAT", "name": "Coating", "operations": [{"seq": 10, "name": "Coat and dry", "work_center_id": coat, "setup_minutes": 30, "run_minutes": 0.02}]}, who)["id"]
        slitting = m.create_routing(*k, {"code": "RT-SLIT", "name": "Slitting", "operations": [{"seq": 10, "name": "Slit and pack", "work_center_id": slit, "setup_minutes": 15, "run_minutes": 0.15}]}, who)["id"]
        for jumbo, (family, mix) in COATING.items():
            lines = [{"item_id": self.items[s], "qty": round(kg * 4000, 4), "scrap_pct": 3} for s, kg in mix.items()]
            m.activate_bom(*k, m.create_bom(*k, {"item_id": self.items[jumbo], "routing_id": coating, "base_qty": 4000, "lines": lines}, who)["id"], who)
            m.set_family(*k, {"item_id": self.items[jumbo], "family": family}, who)
            m.set_item_params(*k, {"item_id": self.items[jumbo], "lead_time_days": 4, "lot_policy": "min_multiple", "min_lot": 500, "lot_size": 500}, who)
        for tape, (jumbo, area) in SLITTING.items():
            lines = [{"item_id": self.items[jumbo], "qty": round(area * 720, 4), "scrap_pct": 4}, {"item_id": self.items["PK-CORE"], "qty": 720, "scrap_pct": 1}, {"item_id": self.items["PK-BOX"], "qty": 10}]
            m.activate_bom(*k, m.create_bom(*k, {"item_id": self.items[tape], "routing_id": slitting, "base_qty": 720, "lines": lines}, who)["id"], who)
            m.set_item_params(*k, {"item_id": self.items[tape], "lead_time_days": 3}, who)
        order = ["Clear", "Brown", "Masking", "Double-sided", "High-temperature"]
        for a, one in enumerate(order):
            for b, two in enumerate(order):
                if a != b:  # the adhesive bath is washed when the glue changes, and longer from dark to light
                    m.set_changeover(*k, {"work_center_id": coat, "from_family": one, "to_family": two, "minutes": 30 if (a, b) == (0, 1) else 40 if (a, b) == (1, 0) else 60 if 4 in (a, b) else 45}, who)

    # ── Things that happen ────────────────────────────────────────────────
    def make(self, sku: str, qty: int, reject: int = 0) -> None:
        k, who = self.k, self.user["owner"]
        wo = self.mfg.create_work_order(*k, {"item_id": self.items[sku], "qty": qty}, who)
        self.mfg.release_work_order(*k, wo["id"], {}, who)
        self.mfg.issue_materials(*k, wo["id"], {}, self.user["stores"])
        card = self.mfg.get_work_order(*k, wo["id"])["job_cards"][0]
        minutes = 30 + 0.02 * qty if sku.startswith("JR-") else 15 + 0.15 * qty
        self.mfg.report_job_card(*k, card["id"], {"minutes": round(minutes * self.rng.uniform(0.96, 1.12)), "qty_good": qty - reject, "qty_rejected": reject, "reject_reason": self.rng.choice(("Edge damage in slitting", "Adhesive lines", "Loose winding")) if reject else "",
                                                  "operator_name": self.rng.choice(("Prakash", "Shabnam", "Ganesh")), "complete": True}, who)
        self.mfg.receive_production(*k, wo["id"], {"qty_good": qty - reject}, self.user["stores"])
        self.mfg.close_work_order(*k, wo["id"], who)

    def can_make(self, sku: str) -> int:
        """As many as the materials in the store allow."""
        if sku in COATING:
            return int(min(self.free(s) / (kg * 1.03) for s, kg in COATING[sku][1].items()))
        jumbo, area = SLITTING[sku]
        return int(min(self.free(jumbo) / (area * 1.04), self.free("PK-CORE") / 1.01, self.free("PK-BOX") * 72))

    def make_tapes(self, need: Dict[str, int]) -> None:
        """Slit what is ordered or low. Coat a jumbo first when the one in the store is too small."""
        for tape, qty in need.items():
            jumbo, area = SLITTING[tape]
            short = qty * area * 1.05 - self.free(jumbo)
            if short > 0:
                batch = min(max(500, round(short * 1.3 / 500) * 500), self.can_make(jumbo))
                if batch >= 50:
                    self.make(jumbo, batch)
            qty = min(qty, self.can_make(tape))
            if qty >= 10:
                self.make(tape, qty, round(qty * self.rng.choice((0, 0.01, 0.015, 0.03))))

    def order(self, buyer: str, sku: str, qty: int, **more: Any) -> Dict[str, Any]:
        order: Dict[str, Any] = self.sales.create_sales_order(*self.k, self.buyers[buyer]["id"], [{"item_id": self.items[sku], "qty": qty, "unit_price": self.price[sku]}], reserve_stock=False, enforce_credit_limit=False, actor_id=self.user["sales"], **more)
        return order

    def take(self, buyer: str, sku: str, qty: int) -> None:
        self.waiting.append((self.order(buyer, sku, qty, deliver_by=(dt.date.today() + dt.timedelta(days=8)).isoformat()), buyer, sku, qty))

    def send(self) -> None:
        for job in list(self.waiting):
            order, buyer, sku, qty = job
            if self.free(sku) >= qty:
                self.waiting.remove(job)
                self.deliver(order, self.buyers[buyer])

    def buy(self, key: str, bill_in: int = 2) -> None:
        days, sells = SUPPLIERS[key][5:]
        lines = []
        for sku in sells:
            use = self.used.get(sku, 0.0)  # a month, on the way things have gone lately
            if key == "import":
                cover, level = 25.0, 8.0
            else:
                cover, level = use * (days / 30 + 1.6), use * (days / 30 + 0.7)
            if self.free(sku) + self.coming.get(sku, 0.0) < level:
                qty = max(1, round(cover - self.free(sku) - self.coming.get(sku, 0.0)))
                self.coming[sku] = self.coming.get(sku, 0.0) + qty
                lines.append({"item_id": self.items[sku], "description": next(i[1] for i in ITEMS if i[0] == sku), "qty": qty, "unit_cost": round(self.cost[sku] * self.rng.uniform(0.97, 1.04), 2), "tax_rate": 18})
        if lines:
            self.purchase(key, lines, bill_in)

    def takes(self, key: str) -> int:
        """Days until an order from this supplier is at the gate."""
        days = SUPPLIERS[key][5]
        return days + (0 if key == "import" else self.rng.randint(-round(days * 0.12), round(days * 0.2)))

    def purchase(self, key: str, lines: List[Dict[str, Any]], bill_in: int = 2) -> None:
        due = self.takes(key)
        po = self.proc.create_po(*self.k, self.vendors[key]["id"], lines, expected_date=(dt.date.today() + dt.timedelta(days=SUPPLIERS[key][5])).isoformat(), actor_id=self.user["owner"])

        def arrive() -> None:
            for line in lines:
                sku = next(s for s, i in self.items.items() if i == line["item_id"])
                self.coming[sku] -= line["qty"]
            self.receive(key, po, lines, bill_in)
        self.on(dt.date.today() + dt.timedelta(days=due), arrive)

    # ── The months, then today ────────────────────────────────────────────
    def run(self, today: Any, months: int = MONTHS) -> None:
        self.last_day = today
        self.waiting: List[Any] = []
        self.coming: Dict[str, float] = {}
        self.months_left = months + 5  # salaries of every month are entered here, not through HR
        first = dt.date(today.year + (today.month - 1 - months) // 12, (today.month - 1 - months) % 12 + 1, 1)
        self.clock.go(first)
        self.company()
        self.catalogue()
        self.factory()
        self.monthly = monthly = {"FG-CLR48": 21500, "FG-BRN48": 17000, "FG-CLR72": 1300, "FG-MSK24": 2700, "FG-DST24": 100}
        plan: Dict[Any, List[Tuple[str, str, int]]] = {}
        day, n = first, 0
        while day <= today:
            left = months - n - 1
            for buyer, sku, qty in wanted(self.rng, n, day.month, left):
                parts = [qty] if qty < 4000 else [qty // 2, qty - qty // 2]
                for i, part in enumerate(parts):
                    plan.setdefault(day.replace(day=min(28, 2 + 13 * i + self.rng.randint(0, 9))), []).append((buyer, sku, part))
            day, n = (day + dt.timedelta(days=32)).replace(day=1), n + 1
        day = first
        while day < today:
            self.clock.go(day)
            for job in sorted((j for j in self.later if j[0] <= day), key=lambda j: j[:2]):
                self.later.remove(job)
                job[2]()
            for row in plan.get(day, []):
                self.take(*row)
            if day.weekday() == 0:
                self.used = self.use_of(monthly, day)
                for key in SUPPLIERS:
                    self.buy(key)
            if day.weekday() in (0, 3):
                need = {}
                for sku in SLITTING:
                    owed = sum(j[3] for j in self.waiting if j[2] == sku)
                    keep = monthly.get(sku, 0) * 0.4
                    if self.free(sku) < owed + keep:
                        need[sku] = round(owed * 1.04 + keep * 1.6 - self.free(sku))
                self.make_tapes(need)
            self.send()
            if (day + dt.timedelta(days=1)).day == 1:
                for sku in monthly:  # what is kept follows the last month's sales
                    sold = sum(q for d, rows in plan.items() if (d.year, d.month) == (day.year, day.month) for b, s, q in rows if s == sku and b != "export")
                    monthly[sku] = max(80, round((monthly[sku] + sold) / 2))
                self.month_end()
            day += dt.timedelta(days=1)
        self.clock.go(today)
        self.this_morning()

    def use_of(self, monthly: Dict[str, float], day: Any) -> Dict[str, float]:
        """Kilograms and pieces a month behind these sales. Paper for masking tape is bought ahead of the paint season."""
        used: Dict[str, float] = {}
        for tape, qty in monthly.items():
            if tape == "FG-MSK24" and day.month in (6, 7, 8, 9):
                qty = 10000
            jumbo, area = SLITTING[tape]
            for sku, kg in COATING[jumbo][1].items():
                used[sku] = used.get(sku, 0.0) + qty * area * kg * 1.08
            used["PK-CORE"] = used.get("PK-CORE", 0.0) + qty * 1.02
            used["PK-BOX"] = used.get("PK-BOX", 0.0) + qty / 72
        used["RM-SIL"] = 2.0
        return used

    def this_morning(self) -> None:
        """The open orders and promises that make today hard."""
        k, who, today = self.k, self.user["owner"], dt.date.today()
        soon = lambda days: (today + dt.timedelta(days=days)).isoformat()  # noqa: E731
        self.order("export", "FG-DST24", 2000, deliver_by=soon(60), customer_po_no="ME/774")                          # no word on cancelling
        self.order("online", "FG-BRN48", 50000, deliver_by=soon(10), customer_po_no="OKR-90021")   # more than the slitting machine can do in time
        self.order("circuit", "FG-HTP25", 250, deliver_by=soon(200), customer_po_no="CE-5518", non_cancellable=True)  # agreed before the film is ordered
        self.order("mart", "FG-CLR48", 7000, deliver_by=soon(6))
        self.order("carton", "FG-CLR48", 3600, deliver_by=soon(9))
        for days, buyer, sku, qty in ((2, "carton", "FG-BRN72", 400), (3, "mart", "FG-CLR72", 700), (3, "auto", "FG-MSK24", 2600), (4, "carton", "FG-BRN72", 350), (5, "mart", "FG-CLR72", 600), (7, "carton", "FG-BRN72", 400), (8, "mart", "FG-CLR72", 500)):
            self.order(buyer, sku, qty, deliver_by=soon(days))  # small ones that make the coating line go to and fro when they are made by date
        cores = self.proc.create_po(*k, self.vendors["core"]["id"], [{"item_id": self.items["PK-CORE"], "description": "Paper Core 3 inch", "qty": 110000, "unit_cost": 1.55, "tax_rate": 18}], actor_id=who)
        self.proc.plan_deliveries(*k, cores["id"], {"first_date": soon(4), "every": "week", "times": 10}, who)
        planner = self.app.services["planning"]
        for back in range(6, 0, -1):  # they said 6,000 and took 4,800
            month = (today.replace(day=1) - dt.timedelta(days=30 * back - 14)).strftime("%Y-%m")
            planner.save_customer_forecast(*k, {"customer_id": self.buyers["carton"]["id"], "item_id": self.items["FG-BRN48"], "month": month, "qty": 6000}, who)
        planner.save_customer_forecast(*k, {"customer_id": self.buyers["carton"]["id"], "item_id": self.items["FG-BRN48"], "month": today.strftime("%Y-%m"), "months": 3, "qty": 7500}, who)
        self.fin.post_journal_entry(*k, [{"account_code": "1400", "debit": 11200000, "credit": 0}, {"account_code": "1010", "debit": 0, "credit": 11200000}], description="Second coating line, paid in full", ref_type="asset", actor_id=who)  # cash is tight from here
        fresh = [n["id"] for n in self.app.db.fetchall("SELECT id FROM dms_notifications WHERE tenant_id = ? AND user_id = ? ORDER BY created_at DESC LIMIT 6", (self.tid, who))]
        self.app.db.execute(f"UPDATE dms_notifications SET read_at = created_at WHERE tenant_id = ? AND id NOT IN ({', '.join('?' for _ in fresh) or 'NULL'})", (self.tid, *fresh))
        self.deals(soon)
        add_leads(self.app.services["leads"], self.k, [self.user["owner"], self.user.get("sales", self.user["owner"])], self.items)

    def deals(self, soon: Any) -> None:
        """One deal at every stage. The last one still needs its customer and product, which its purchase order sets up."""
        k, who, sell = self.k, self.user["owner"], self.sales
        new = sell.create_deal(*k, {"company_name": "Phoolmati Gift Boxes", "name": "S. Iyer", "phone": "0000000001", "source": "web", "application": "Closing gift boxes without a visible edge", "qty": 3000}, who)
        sell.update_opportunity(*k, new["id"], {"value": 84000}, who)
        found = sell.create_deal(*k, {"company_name": "Sagvani Logistics", "name": "R. Kadam", "phone": "0000000002", "source": "referral", "application": "Sealing 5-ply cartons that travel for ten days", "item_id": self.items["FG-CLR72"], "qty": 8000, "target_price": 57, "needed_by": soon(45)}, who)
        sell.update_opportunity(*k, found["id"], {"stage": "qualification"}, who)
        trial = sell.create_deal(*k, {"company_name": "Ekdara Solar Panels", "name": "M. Thakur", "phone": "0000000003", "source": "campaign", "application": "Holding cells in place at 150 degrees while the panel is laminated", "item_id": self.items["FG-HTP25"], "qty": 1200, "target_price": 160, "needed_by": soon(90)}, who)
        for kind, what, qty, back, ask in (("data_sheet", "Data sheet, High-temperature Tape 25mm", "", 20, ""), ("sample", "High-temperature Tape 25mm x 33m", "6 rolls", 12, soon(-2))):
            sell.save_trial(*k, trial["id"], {"kind": kind, "description": what, "qty": qty, "sent_on": soon(-back), "follow_up_on": ask}, who)
        ready = sell.create_deal(*k, {"company_name": "Gulmohar Bakers", "name": "T. Joshi", "phone": "0000000004", "source": "referral", "application": "Closing bread bags, must not smell", "product_name": "Bag Closing Tape 12mm x 65m", "qty": 6000, "uom": "ROLL", "target_price": 11, "needed_by": soon(30)}, who)
        sent = sell.save_trial(*k, ready["id"], {"kind": "sample", "description": "Slit from the clear jumbo roll, 12mm", "qty": "20 rolls", "sent_on": soon(-15)}, who)
        sell.save_trial(*k, ready["id"], {"result": "passed", "remarks": "No smell, holds in the freezer too"}, who, sent["trials"][0]["id"])
        sell.update_opportunity(*k, ready["id"], {"stage": "negotiation", "probability_pct": 80}, who)
        for name, why, value in (("Varnika Garments", "Price", 120000), ("Tejvani Movers", "Delivery too late", 260000)):
            gone = sell.create_deal(*k, {"company_name": name, "source": "campaign", "application": "Carton sealing", "value": value}, who)
            sell.update_opportunity(*k, gone["id"], {"stage": "lost", "lost_reason": why}, who)

    # ── People, and orders that customers have just sent ──────────────────
    def staff(self) -> None:
        """Who works here, who can run which machine, and who is away this week. Pay is left out."""
        hr, k, who, today = self.app.services["hrms"], self.k, self.user["owner"], dt.date.today()
        hr.ensure_defaults(*k, who)
        shift = hr.save_shift(*k, {"name": "Works", "start_time": "08:00", "end_time": "16:30", "break_minutes": 30}, who)["id"]
        teams = {name: hr.save_department(*k, {"name": name}, who)["id"] for name in dict.fromkeys(row[2] for row in STAFF)}
        staff: Dict[str, str] = {}
        for n, (name, job, team, login, _) in enumerate(STAFF):
            staff[name] = hr.create_employee(*k, {"full_name": name, "designation": job, "department_id": teams[team], "shift_id": shift, "joined_on": dt.date(today.year - 2 - n % 5, 1 + n, 1).isoformat(), "track_attendance": False, "work_email": "" if login else f"{name.split()[0].lower()}@chipkavi.example"}, who)["id"]
            if login in self.user:
                hr.link_login(*k, staff[name], {"user_id": self.user[login]}, who)
        for centre in self.mfg.list_work_centers(*k):
            self.app.services["po_automation"].set_crew(*k, centre["id"], {"employee_ids": [staff[row[0]] for row in STAFF if centre["code"] in row[4]]}, who)
        unpaid = next(t["id"] for t in hr.list_leave_types(*k) if t["code"] == "LWP")
        first = today + dt.timedelta(days=1)
        away = hr.request_leave(*k, staff["Prakash Jadhav"], {"leave_type_id": unpaid, "from_date": first.isoformat(), "to_date": (first + dt.timedelta(days=3)).isoformat()}, who)
        hr.decide_leave(*k, away["id"], {"decision": "approved"}, who)

    def customer_orders(self, incoming: Any) -> None:
        """Three purchase orders: one set up, one with questions, one ready for the go-ahead."""
        today, incoming.background = dt.date.today(), False
        sales = self.app.auth.get_user(self.tid, self.user["sales"])
        for buyer, number, days, *rows in (
            ("shops", "SS/PO/118", 45, "FG-CLR24\tClear Tape 24mm x 65m\t1440\tRoll\t21"),
            ("auto", "ABW-2291", 25, "AB-4410\tMasking tape 1 inch, 20 m\t600\tRoll\t15", "FG-DST24\tDouble-sided Tape 24mm x 25m\t60\tRoll\t25"),
            ("paint", "RPS/26/077", 55, "FG-MSK24\tMasking Tape 24mm x 20m\t7200\tRoll\t15", "FG-BRN48\tBrown Packing Tape 48mm x 65m\t2400\tRoll\t40", "FG-DST24\tDouble-sided Tape 24mm x 25m\t1800\tRoll\t28"),
        ):
            c = self.buyers[buyer]
            order = incoming.take_in(*self.k, {"text": "\n".join([c["name"], *([f"GSTIN: {c['gstin']}"] if c.get("gstin") else []), "PURCHASE ORDER", f"PO No: {number}", f"PO Date: {today:%d/%m/%Y}", f"Delivery date: {today + dt.timedelta(days=days):%d/%m/%Y}", "",
                                                           "Sl\tItem code\tDescription\tQty\tUnit\tRate", *(f"{n}\t{row}" for n, row in enumerate(rows, 1)), "", "Freight extra. Payment as agreed."])}, sales)
            if buyer == "shops":  # already accepted, so its people are taken when the next order is planned
                incoming.go_ahead(*self.k, order["id"], order["plan"]["key"], self.app.auth.get_user(self.tid, self.user["owner"]))


def build(db_path: str, today: Any = None, months: int = MONTHS) -> Dict[str, Any]:
    if os.path.exists(db_path):
        raise SystemExit(f"{db_path} already exists. Delete it or choose another path with --db.")
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    clock = Clock()
    today = today or clock.real_date.today()
    if today <= clock.real_date.today():
        clock.limit = clock.now
    try:
        with clock:
            clock.go(today - dt.timedelta(days=31 * months))
            app = ERPApplication(AppConfig.from_env(db_path=db_path))
            demo = Tapes(app, clock)
            with app.db.transaction(demo.tid):
                demo.run(today, months)
                if {"hrms", "po_automation"} <= set(app.services):
                    demo.staff()
                    demo.customer_orders(app.services["po_automation"])
        fin = app.services["finance"]
        held = sum(i["stock_value"] for i in app.services["inventory"].list_items(*demo.k))
        out = {"balanced": fin.trial_balance(*demo.k)["balanced"], "stock_account": fin.get_account_balance(*demo.k, "1200")["balance"], "stock_value": round(held, 2), "statements": fin.financial_statements(*demo.k), "late": len(demo.waiting)}
        app.db.close()
    except BaseException:
        for end in ("", "-wal", "-shm"):  # only what this run made: the file did not exist before
            if os.path.exists(db_path + end):
                os.remove(db_path + end)
        raise
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build the demo tape maker in a new database")
    parser.add_argument("--db", default="./data/demo/tapes.db")
    args = parser.parse_args(argv)
    out = build(args.db)
    print(f"Ready: {args.db}\nBooks balance: {out['balanced']}. Stock in the accounts {out['stock_account']}, in the store {out['stock_value']}.")
    print("Sign in with " + ", ".join(email.replace("navrang", "chipkavi") for _, email, *_ in PEOPLE) + f"\nPassword for all of them: {PASSWORD}")
    print(f"Start it: python3 erp_cli.py serve --db {args.db} --port 8092 --host 127.0.0.1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
