"""Play the tape maker forward, one day at a time, with invented events, and let the stock planner react every morning. No AI is used.

    python3 -m tools.simulate_tapes --db ./data/demo/tapes-simulation.db
    python3 erp_cli.py serve --db ./data/demo/tapes-simulation.db --port 8092 --host 127.0.0.1

The last three months up to today are played twice with the same customers, the same troubles and the same luck. Once the factory is run
the old way: it buys on Mondays and makes on Mondays and Thursdays, by fixed levels. Once it does what the planner says each morning.
Every order, delivery, work order, invoice and payment is a normal record, made through the ERP's own services. What was invented, and
when, is only known to the simulation. The planner has to find out from the records, so its warnings can be checked against the truth.
It never writes to a database that already exists. Every name is made up.
"""
from __future__ import annotations

import argparse
import datetime as dt
import multiprocessing
import os
import random
import sys
import tempfile
import uuid
from collections import defaultdict
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple
from unittest import mock

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.planning import simulation
from packages.modules.planning.sequence import Job, change
from tools.demo_company import PASSWORD, PEOPLE, Clock
from tools.demo_tapes import COATING, CUSTOMERS, ITEMS, MONTHS, SLITTING, SUPPLIERS, Tapes, wanted

SEED = 3
OLD, PLANNER = "old", "planner"
NAMES = {sku: name for sku, name, *_ in ITEMS}
WHO = {key: name for key, name, *_ in CUSTOMERS}
SELLER = {sku: key for key, s in SUPPLIERS.items() for sku in s[6]}
PER = {"JR": 0.02, "FG": 0.15}   # minutes of one square metre, and of one roll
SETUP = {"JR": 30.0, "FG": 15.0}


OVERTIME_FROM = 200000     # rupees of late orders
OVERTIME_PAY = 2600        # rupees a day


class Event(NamedTuple):
    day: int             # of the simulation, from 0
    kind: str
    who: str = ""        # key of a customer or supplier, a machine, or an item
    days: int = 0        # how long it lasts, or how many days later
    share: float = 0.0


def invent(seed: int, length: int) -> List[Event]:
    """What goes wrong, and what goes unexpectedly well. Each kind comes at least once, on a day, with a size and for someone that chance picks."""
    rng = random.Random(f"events {seed}")
    at = lambda first, last: rng.randint(round(first * length), max(round(first * length), round(last * length)))  # noqa: E731
    buyers = ["mart", "carton"]
    rng.shuffle(buyers)
    events = [
        Event(at(0.02, 0.15), "pays_later", buyers[0], rng.randint(30, 50)), Event(at(0.2, 0.4), "stops", "shops"), Event(at(0.12, 0.35), "cancels", "export"),
        Event(at(0.1, 0.3), "grows", buyers[1], share=rng.choice((0.25, 0.35, 0.5))),
        Event(at(0.05, 0.3), "slow_supplier", rng.choice(("glue", "film", "core")), rng.randint(10, 18), 35), Event(at(0.3, 0.7), "short_delivery", rng.choice(("glue", "core", "film")), 9, 0.6),
        Event(at(0.25, 0.6), "price_rise", rng.choice(("film", "glue")), share=rng.choice((0.08, 0.12, 0.15))),
        Event(at(0.1, 0.45), "machine_stops", "SLIT", rng.randint(2, 4)), Event(at(0.5, 0.9), "machine_stops", "COAT", rng.randint(2, 3)),
        Event(at(0.2, 0.6), "bad_batch", rng.choice(("JR-CLR", "JR-BRN")), 12, rng.choice((0.06, 0.08, 0.1))), Event(at(0.45, 0.8), "strike", days=rng.randint(3, 5)), Event(at(0.3, 0.8), "power_cuts", days=6, share=0.4),
    ]
    events += [Event(at(0.05, 0.95), "rush", rng.choice(("mart", "carton", "online")), rng.randint(3, 5), rng.choice((0.3, 0.5, 0.7))) for _ in range(3)]
    events += [Event(at(0.02, 0.3), "lead", "won"), Event(at(0.1, 0.5), "lead", "won"), Event(at(0.1, 0.6), "lead", "lost")]
    return sorted(events)


LEADS = [("Tarangini Textiles", "P. Nair", "FG-CLR48", 2400), ("Hastamudra Handicrafts", "L. Fernandes", "FG-BRN48", 1800), ("Rasayani Spices", "D. Kulkarni", "FG-CLR72", 900), ("Madhuban Nurseries", "H. Singh", "FG-MSK24", 700)]


class Life(Tapes):
    """The same company, living on day by day. `way` is who decides what to buy and make."""

    def __init__(self, app: ERPApplication, clock: Clock, seed: int, way: str) -> None:
        super().__init__(app, clock)
        self.seed, self.way, self.living = seed, way, False
        self.planner = app.services["planning"]
        self.pay_extra: Dict[str, int] = {}
        self.slow: Dict[str, Tuple[Any, int]] = {}       # supplier: until which order day, and days longer
        self.short: Dict[str, Tuple[float, int]] = {}
        self.dearer: Dict[str, float] = {}
        self.bigger: Dict[str, float] = {}
        self.left_us: Set[str] = set()
        self.down: Dict[str, Any] = {}                   # machine: stands still until this day
        self.weak_until: Any = None
        self.weak = 0.0
        self.longer = False
        self.leads = 0
        self.bad: Dict[str, Tuple[Any, float]] = {}      # jumbo: until when, share rejected
        self.closed_until: Any = None
        self.extra: List[Tuple[Any, str, str, int]] = []
        self.todo: Dict[str, int] = {}
        self.warned: Dict[str, float] = {}
        self.totals: Dict[str, float] = defaultdict(float)

    def company(self) -> None:
        super().company()
        self.app.services["documents"].update_profile(*self.k, {"name": "Chipkavi Tapes (Simulation)", "legal_name": "Chipkavi Tapes (Simulated Company)"}, self.user["owner"])

    def chance(self, *what: Any) -> random.Random:
        """Luck that belongs to one order or delivery, so that both ways of working meet the same."""
        return random.Random(":".join(str(w) for w in (self.seed, *what)))

    def until(self, days: int) -> Any:
        return dt.date.today() + dt.timedelta(days=days)

    # ── Customers ─────────────────────────────────────────────────────────
    def month(self, n: int, first: Any) -> Dict[Any, List[Tuple[str, str, int]]]:
        """What the usual customers will order in this month, before anything unusual happens."""
        rng = self.chance("month", n)
        plan: Dict[Any, List[Tuple[str, str, int]]] = {}
        for buyer, sku, qty in wanted(rng, MONTHS + n, first.month, -1 - n):
            parts = [qty] if qty < 4000 else [qty // 2, qty - qty // 2]
            for i, part in enumerate(parts):
                plan.setdefault(first.replace(day=min(28, 2 + 13 * i + rng.randint(0, 9))), []).append((buyer, sku, part))
        return plan

    def open_lines(self) -> List[Dict[str, Any]]:
        """Everything still to be sent, the earliest promise first."""
        rows = self.app.db.fetchall("SELECT o.id AS order_id, o.order_no, o.customer_id, l.id, l.item_id, l.qty, l.delivered_qty, l.unit_price, l.promised_date FROM sales_orders o JOIN sales_order_lines l ON l.tenant_id = o.tenant_id AND l.order_id = o.id "
                                    "WHERE o.tenant_id = ? AND o.company_id = ? AND o.status NOT IN ('cancelled', 'invoiced') ORDER BY l.promised_date, o.order_no, l.id", self.k)
        return [{**r, "left": float(r["qty"]) - float(r["delivered_qty"]), "price": float(r["unit_price"]), "sku": self.sku[r["item_id"]]} for r in rows if float(r["qty"]) > float(r["delivered_qty"])]

    def dispatch(self) -> None:
        """Send what is ready, in the order of the promises. Of a large order that is due, as much as there is."""
        today = dt.date.today().isoformat()
        there: Dict[str, int] = {}
        for ln in self.open_lines():
            have = there.setdefault(ln["sku"], int(self.free(ln["sku"])))
            due = ln["promised_date"] or today
            qty = min(have, int(ln["left"]))
            there[ln["sku"]] = have - qty  # nobody later in line gets it
            whole = qty >= ln["left"]
            if qty <= 0 or due > self.until(8).isoformat() or not (whole or (due <= today and qty >= 500)):
                continue
            buyer = self.buyer[ln["customer_id"]]
            inv = self.sales.deliver_and_invoice(*self.k, ln["order_id"], self.main, "Sindoori Roadlines", f"LR-{self.chance(ln['order_no'], today).randint(10000, 99999)}", actor_id=self.user["stores"], quantities={ln["id"]: qty})["invoice"]
            late = max(0, (dt.date.today() - dt.date.fromisoformat(due[:10])).days)
            self.totals["sent"] += qty * ln["price"]
            self.totals["rolls"] += qty
            self.totals["late"] += qty * ln["price"] if late else 0.0
            self.totals["late_days"] += qty * ln["price"] * late
            self.did("sent", f"{qty:,} {NAMES[ln['sku']]} to {buyer['name']}" + (f", {late} {'day' if late == 1 else 'days'} late" if late else ""))
            luck = self.chance("pays", ln["order_no"], ln["delivered_qty"])
            key = buyer["key"]
            pay = dt.date.today() + dt.timedelta(days=max(1, int(buyer["payment_terms_days"]) + buyer["delay"] + self.pay_extra.get(key, 0) + luck.randint(-3, 6)))
            self.on(pay, lambda c=buyer, i=inv: self.collect(c, i["id"], float(i["grand_total"])))

    def lead(self, number: int, won: bool) -> None:
        """An enquiry goes the whole way: sample, trial, quote, and a PO or a no."""
        who, name, sku, qty = LEADS[(self.leads + self.seed) % len(LEADS)]  # never the same company twice
        self.leads += 1
        k, boss, item = self.k, self.user["owner"], self.items[sku]
        deal = self.sales.create_deal(*k, {"company_name": who, "name": name, "phone": f"00000001{number:02d}", "source": "web", "application": "Carton sealing", "item_id": item, "qty": qty, "target_price": self.price[sku], "needed_by": self.until(25).isoformat()}, boss)
        sample = self.sales.save_trial(*k, deal["id"], {"kind": "sample", "description": NAMES[sku], "qty": "12 rolls", "sent_on": dt.date.today().isoformat()}, boss)["trials"][0]["id"]

        def answer() -> None:
            self.sales.save_trial(*k, deal["id"], {"result": "passed" if won else "failed", "remarks": "" if won else "Opens in the cold store"}, boss, sample)
            if not won:
                self.sales.update_opportunity(*k, deal["id"], {"stage": "lost", "lost_reason": "Did not pass the trial"}, boss)
                self.happened("lost_lead", f"{who} did not buy: the sample opened in their cold store")
                return
            self.sales.quote_deal(*k, deal["id"], {"state_code": "27"}, boss)

        def order() -> None:
            made = self.sales.receive_deal_po(*k, deal["id"], {"customer_po_no": f"PO/{100 + number}", "deliver_by": self.until(12).isoformat()}, boss)
            key = f"lead{number}"
            row = self.app.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (self.tid, made["customer_id"]))
            self.buyers[key] = self.buyer[made["customer_id"]] = {**row, "delay": 4, "key": key}
            self.happened("new_customer", f"{who} sends its first PO: {qty:,} {NAMES[sku]}")
            for n in range(1, 5):
                self.extra.append((self.until(28 * n), key, sku, round(qty * self.chance(who, n).uniform(0.85, 1.2))))
        self.happened("enquiry", f"{who} asks for a sample of {NAMES[sku]}")
        self.on(self.until(6), answer)
        if won:
            self.on(self.until(11), order)

    # ── Suppliers ─────────────────────────────────────────────────────────
    def takes(self, key: str) -> int:
        days = SUPPLIERS[key][5]
        if not self.living:
            return super().takes(key)  # the 26 months before
        until, more = self.slow.get(key, (None, 0))
        usual = 0 if key == "import" else self.chance("takes", key, dt.date.today()).randint(-round(days * 0.12), round(days * 0.2))
        return days + usual + (more if until and dt.date.today() <= until else 0)

    def purchase(self, key: str, lines: List[Dict[str, Any]], bill_in: int = 2) -> None:
        if not self.living:
            return super().purchase(key, lines, bill_in)
        for ln in lines:
            ln["unit_cost"] = round(self.cost[self.sku[ln["item_id"]]] * self.chance("price", key, dt.date.today(), ln["description"]).uniform(0.97, 1.04) * (1 + self.dearer.get(key, 0.0)), 2)
        po = self.proc.create_po(*self.k, self.vendors[key]["id"], lines, expected_date=self.until(SUPPLIERS[key][5]).isoformat(), actor_id=self.user["owner"])
        self.did("bought", ", ".join(f"{ln['qty']:,} {ln['description']}" for ln in lines) + f" from {SUPPLIERS[key][0]}")
        self.totals["orders"] += 1
        self.on(self.until(self.takes(key)), lambda: self.arrive(key, po, lines, bill_in))

    def arrive(self, key: str, po: Dict[str, Any], lines: List[Dict[str, Any]], bill_in: int = 2, rest: bool = False) -> None:
        if self.closed_until and dt.date.today() < self.closed_until:
            self.on(self.closed_until, lambda: self.arrive(key, po, lines, bill_in, rest))
            return
        if key in self.short and not rest:
            share, later = self.short.pop(key)
            self.happened("short_delivery", f"{SUPPLIERS[key][0]} brings only {share:.0%} of an order. The rest comes {later} days later")
            missing = [{**ln, "qty": ln["qty"] - round(ln["qty"] * share)} for ln in lines]
            lines = [{**ln, "qty": round(ln["qty"] * share)} for ln in lines]
            self.on(self.until(later), lambda: self.arrive(key, po, [ln for ln in missing if ln["qty"] > 0], bill_in, True))
        lines = [ln for ln in lines if ln["qty"] > 0]
        if not lines:
            return
        for ln in lines:
            self.coming[self.sku[ln["item_id"]]] -= ln["qty"]
        self.did("came", ", ".join(f"{ln['qty']:,} {ln['description']}" for ln in lines) + f" from {SUPPLIERS[key][0]}")
        self.receive(key, po, lines, bill_in)

    def buy_as_planned(self, plan: Dict[str, Any]) -> None:
        """Every material the planner marks with "Get more now", in the quantity it names."""
        orders: Dict[str, List[Dict[str, Any]]] = {}
        for r in [*plan["products"], *plan["materials"]]:
            sku = self.sku[r["id"]]
            if r["how"] == "buy" and r["state"] in ("short", "out") and r["more"] > 0:
                orders.setdefault(SELLER[sku], []).append({"item_id": r["id"], "description": NAMES[sku], "qty": max(1, int(r["more"] + 0.999)), "unit_cost": 0.0, "tax_rate": 18})
        for key, lines in orders.items():
            for ln in lines:
                sku = self.sku[ln["item_id"]]
                self.coming[sku] = self.coming.get(sku, 0.0) + ln["qty"]
            self.purchase(key, lines)

    # ── The factory ───────────────────────────────────────────────────────
    def run_machine(self, code: str, jobs: List[Tuple[str, int]]) -> None:
        """Run the jobs in this order until the working hours of the day are used up. Changing over takes its time."""
        centres = self.planner._centres(*self.k, self.mfg.planning_facts(*self.k, [], weeks=1), dt.date.today())
        centre = centres[self.centre[code]]
        left = float(centre.minutes[0])
        if code in self.down and dt.date.today() < self.down[code]:
            left = 0.0
        if self.weak_until and dt.date.today() < self.weak_until:
            left *= 1 - self.weak
        self.totals[f"minutes_{code}"] += float(centre.minutes[0])
        kind, last = ("JR" if code == "COAT" else "FG"), centre.last
        for sku, qty in jobs:
            family = COATING[sku][0] if kind == "JR" else ""
            lost = change(centre, last, Job("", self.items[sku], setup=SETUP[kind], family=family))
            wanted_qty = min(qty, int((left - lost) / PER[kind]))
            can = min(wanted_qty, self.can_make(sku))
            if can < wanted_qty and can < 50:
                self.dry.add(sku)
            if can < min(qty, 10) or can <= 0:
                continue
            until, share = self.bad.get(sku if kind == "JR" else SLITTING[sku][0], (None, 0.0))
            rate = self.chance("reject", sku, dt.date.today()).choice((0, 0.01, 0.015, 0.03)) if kind == "FG" else 0.0
            if kind == "FG" and until and dt.date.today() < until:
                rate += share
            reject = min(can - 1, round(can * rate))
            self.make(sku, can, reject)
            self.did("made", f"{can:,} {NAMES[sku]}" + (f", {reject:,} rejected" if reject else ""))
            left -= lost + can * PER[kind]
            last = (self.items[sku], family)
            self.totals["changeovers"] += 1 if lost else 0
            self.totals["lost_minutes"] += lost
            self.totals[f"busy_{code}"] += can * PER[kind]
            if kind == "FG":
                self.totals["made"] += can - reject
                self.totals["rejected"] += reject

    def overtime(self, late: float, why: str) -> None:
        """Both ways may work three hours longer a day. The difference is when they find out that it is needed."""
        on = late > (0 if self.longer else OVERTIME_FROM)
        if on != self.longer:
            self.longer = on
            self.app.db.execute("UPDATE mfg_shifts SET end_time = ? WHERE tenant_id = ? AND company_id = ? AND code = 'GEN'", ("19:30" if on else "16:30", *self.k))
            self.did("hours", f"Three hours of overtime a day from today, because {why}" if on else "Back to normal hours")
        if on:
            self.totals["overtime"] += 3
            self.fin.record_expense(*self.k, "6000", OVERTIME_PAY, "Overtime of the day", actor_id=self.user["accounts"])

    def make_as_planned(self, work: Dict[str, Any]) -> None:
        today = dt.date.today().isoformat()
        jobs = {m["id"]: [(self.sku[r["item"]], int(r["qty"])) for r in m["runs"] if r["start"] <= today] for m in work["machines"]}
        for code in ("COAT", "SLIT"):
            self.run_machine(code, jobs.get(self.centre[code], []))

    def make_as_before(self) -> None:
        """On Mondays and Thursdays what is ordered or low is listed, and worked off by the earliest promise."""
        lines = self.open_lines()
        if dt.date.today().weekday() in (0, 3):
            self.todo = {}
            for sku in SLITTING:
                owed = sum(ln["left"] for ln in lines if ln["sku"] == sku)
                keep = self.monthly.get(sku, 0) * 0.4
                if self.free(sku) < owed + keep:
                    self.todo[sku] = round(owed * 1.04 + keep * 1.6 - self.free(sku))
        first = {ln["sku"]: ln["promised_date"] or "" for ln in reversed(lines)}
        tapes = sorted((s for s, q in self.todo.items() if q >= 10), key=lambda s: (first.get(s, "9999"), s))
        coat: Dict[str, int] = {}
        for sku in tapes:
            jumbo, area = SLITTING[sku]
            coat[jumbo] = coat.get(jumbo, 0) + round(self.todo[sku] * area * 1.05 * 1.3)
        self.run_machine("COAT", [(j, max(500, -(-round(q - self.free(j)) // 500) * 500)) for j, q in coat.items() if q > self.free(j)])
        before = {s: self.free(s) for s in tapes}
        self.run_machine("SLIT", [(s, self.todo[s]) for s in tapes])
        for s in tapes:
            self.todo[s] -= round(self.free(s) - before[s])

    # ── What happens, and who knows ───────────────────────────────────────
    def happened(self, kind: str, text: str) -> None:
        self.today_log["events"].append({"kind": kind, "text": text})

    def did(self, what: str, text: str) -> None:
        self.today_log["did"].setdefault(what, []).append(text)

    def track(self, text: str, belief: str, truth: str, read: Callable[[Dict[str, Any], Dict[str, Any]], Optional[float]], goal: Callable[[float], float], words: str) -> None:
        """Follow what the planner believes about something that has changed. It is not told."""
        before = read(self.look, self.seen) if self.look else None
        self.tracks.append({"event": text, "began": dt.date.today().isoformat(), "belief": belief, "truth": truth, "before": before, "now": before, "noticed": None, "words": words, "read": read, "goal": goal(before or 0.0), "up": goal(before or 0.0) >= (before or 0.0)})

    def strikes(self, e: Event, number: int) -> None:
        today = dt.date.today()
        who = WHO.get(e.who) or (SUPPLIERS[e.who][0] if e.who in SUPPLIERS else NAMES.get(e.who, e.who))
        text = ""
        if e.kind == "pays_later":
            self.pay_extra[e.who] = e.days
            text = f"{who} starts to pay {e.days} days later than before"
            cid = self.buyers[e.who]["id"]
            self.track(text, "Chance that they pay over 30 days late", "nearly always", lambda look, _: next((100 * float(b["very_late"]) for b in look["buyers"] if b["id"] == cid), None), lambda v: 50.0, "chance")
        elif e.kind == "stops":
            self.left_us.add(e.who)
            text = f"{who} goes to a competitor and says nothing"
            cid = self.buyers[e.who]["id"]
            self.track(text, "Expected from them next month", "0 rolls", lambda _, plan: sum(c["next"][1] for r in plan["products"] for c in r["customers"] if c["id"] == cid and c["next"]), lambda v: v / 2, "rolls")
        elif e.kind == "grows":
            self.bigger[e.who] = 1 + e.share
            text = f"{who} orders {e.share:.0%} more from now on"
            cid = self.buyers[e.who]["id"]
            read = lambda _, plan: sum(c["next"][1] for r in plan["products"] for c in r["customers"] if c["id"] == cid and c["next"])  # noqa: E731
            now = read({}, self.seen)
            self.track(text, "Expected from them next month", f"about {now * (1 + e.share):,.0f} rolls", read, lambda v: v * (1 + e.share / 2), "rolls")
        elif e.kind == "cancels":
            ln = next((x for x in self.open_lines() if x["customer_id"] == self.buyers[e.who]["id"]), None)
            if ln and not float(ln["delivered_qty"]):
                self.sales.cancel_sales_order(*self.k, ln["order_id"], "Their buyer changed the packing", self.user["sales"])
                text = f"{who} cancels {ln['order_no']}: {ln['left']:,.0f} {NAMES[ln['sku']]}"
        elif e.kind == "slow_supplier":
            self.slow[e.who] = (self.until(e.days and int(e.share)), e.days)
            item = self.items[SUPPLIERS[e.who][6][0]]
            text = f"{who} needs {e.days} days longer for everything ordered in the next {int(e.share)} days"
            self.track(text, f"Days until {NAMES[SUPPLIERS[e.who][6][0]]} comes", f"about {SUPPLIERS[e.who][5] + e.days} days", lambda look, _: next((float(s["days"]) for s in look["suppliers"] if s["id"] == item), None), lambda v: v + e.days * 0.25, "days")
        elif e.kind == "short_delivery":
            self.short[e.who] = (e.share, e.days)
        elif e.kind == "price_rise":
            self.dearer[e.who] = e.share
            item, name = self.items[SUPPLIERS[e.who][6][0]], NAMES[SUPPLIERS[e.who][6][0]]
            text = f"{who} raises its prices by {e.share:.0%}"
            cost = lambda *_: float((self.app.db.fetchone("SELECT l.unit_cost FROM proc_po_lines l JOIN proc_purchase_orders p ON p.tenant_id = l.tenant_id AND p.id = l.po_id WHERE l.tenant_id = ? AND l.item_id = ? ORDER BY p.order_date DESC, p.po_no DESC LIMIT 1", (self.tid, item)) or {"unit_cost": 0})["unit_cost"])  # noqa: E731
            self.track(text, f"Price of {name} in the cash forecast", f"about ₹{self.cost[SUPPLIERS[e.who][6][0]] * (1 + e.share):,.0f}", cost, lambda v: v * (1 + e.share / 2), "rupees")
        elif e.kind == "machine_stops":
            self.down[e.who] = self.until(e.days)
            text = f"The {'slitting machine' if e.who == 'SLIT' else 'coating line'} breaks down for {e.days} days"
        elif e.kind == "power_cuts":
            self.weak_until, self.weak = self.until(e.days), e.share
            text = f"Power cuts: the machines lose {e.share:.0%} of their hours for {e.days} days"
        elif e.kind == "bad_batch":
            self.bad[e.who] = (self.until(e.days), e.share)
            tape = next(t for t, (j, _) in SLITTING.items() if j == e.who)
            text = f"A bad batch of film: {e.share:.0%} more of what is slit from {who} is thrown away, for {e.days} days"
            self.track(text, f"Rejects counted for {NAMES[tape]}", "higher than before, over the year", lambda *_: 100 * self.planner.losses(*self.k).get(self.items[tape], {"rate": 0.0})["rate"], lambda v: v + 0.1, "percent")
        elif e.kind == "strike":
            self.closed_until = self.until(e.days)
            text = f"Transport strike: for {e.days} days nothing comes in and nothing goes out"
        elif e.kind == "rush" and e.who not in self.left_us:
            sku = "FG-CLR48" if e.who != "online" else "FG-BRN48"
            qty = round(6000 * e.share / 100) * 100
            self.take_order(e.who, sku, qty, e.days)
            text = f"{who} wants {qty:,} {NAMES[sku]} in {e.days} days"
        elif e.kind == "lead":
            self.lead(number, e.who == "won")
        if text:
            self.happened(e.kind, text)

    def take_order(self, buyer: str, sku: str, qty: int, days: int) -> None:
        self.order(buyer, sku, qty, deliver_by=self.until(days).isoformat())
        self.totals["ordered"] += qty * self.price[sku]

    # ── The days ──────────────────────────────────────────────────────────
    def month_end(self) -> None:
        self.months_left += 1 if self.living else 0  # salaries go on being entered here
        super().month_end()

    def figures(self) -> Dict[str, Any]:
        balance = lambda code: float(self.fin.get_account_balance(*self.k, code)["balance"])  # noqa: E731
        stock = {"raw": 0.0, "half": 0.0, "finished": 0.0}
        for i in self.inv.list_items(*self.k):
            stock["finished" if i["sku"].startswith("FG-") else "half" if i["sku"].startswith("JR-") else "raw"] += float(i["stock_value"])
        late = [ln for ln in self.open_lines() if (ln["promised_date"] or "9") < dt.date.today().isoformat()]
        return {"cash": round(balance("1000") + balance("1010")), **{k: round(v) for k, v in stock.items()}, "owed": round(balance("1100")), "owe": round(balance("2000")), "late_orders": len(late), "late_value": round(sum(ln["left"] * ln["price"] for ln in late))}

    def look_ahead(self) -> None:
        """The daily check. Only what is new or clearly more likely than when it was last said is written down."""
        self.seen = self.planner.plan(*self.k)
        self.look = self.planner.outlook(*self.k)
        for r in self.look["risks"]:
            if r["kind"] not in ("idle", "switch") and r["chance"] >= 0.2 and r["chance"] >= self.warned.get(r["key"], 0.0) + 0.25:
                self.today_log["warnings"].append({k: r[k] for k in ("kind", "title", "chance", "when", "do", "cost")})
                self.warned[r["key"]] = r["chance"]
        now = {r["key"]: r["chance"] for r in self.look["risks"]}
        for key, was in list(self.warned.items()):  # it can be said again once it has passed
            if now.get(key, 0.0) < was - 0.25:
                self.warned[key] = now.get(key, 0.0)
        for t in self.tracks:
            value = t["read"](self.look, self.seen)
            if value is None:
                continue
            t["now"] = value
            if not t["noticed"] and t["began"] < dt.date.today().isoformat() and (value >= t["goal"] if t["up"] else value <= t["goal"]):
                t["noticed"] = dt.date.today().isoformat()
        self.bands.append({"day": dt.date.today().isoformat(), "weeks": self.look["weeks"][:4]})
        self.expected_out.append({"day": dt.date.today().isoformat(), "materials": [[s["id"], s["when"]] for s in self.look["suppliers"] if s["short"] >= 0.5 and s["when"]]})

    def live(self, start: Any, today: Any, tell: Callable[[str], None] = lambda text: None) -> Dict[str, Any]:
        self.sku = {i: s for s, i in self.items.items()}
        for key, row in self.buyers.items():
            row["key"] = key
        self.buyer = {row["id"]: row for row in self.buyers.values()}
        self.centre = {w["code"]: w["id"] for w in self.mfg.list_work_centers(*self.k)}
        self.living = True
        self.dry: Set[str] = set()
        self.tracks: List[Dict[str, Any]] = []
        self.look: Dict[str, Any] = {}
        self.seen: Dict[str, Any] = {}
        self.bands: List[Dict[str, Any]] = []
        self.expected_out: List[Dict[str, Any]] = []
        cores = self.app.db.fetchone("SELECT id FROM proc_purchase_orders WHERE tenant_id = ? AND vendor_id = ? ORDER BY po_no DESC LIMIT 1", (self.tid, self.vendors["core"]["id"]))
        self.coming["PK-CORE"] = self.coming.get("PK-CORE", 0.0) + 110000
        for n in range(10):
            self.on(start + dt.timedelta(days=4 + 7 * n), lambda: self.arrive("core", cores, [{"item_id": self.items["PK-CORE"], "description": NAMES["PK-CORE"], "qty": 11000}]))
        length = (today - start).days
        events = invent(self.seed, length)
        days: List[Dict[str, Any]] = []
        usual: Dict[Any, List[Tuple[str, str, int]]] = {}
        day, n = start, 0
        while day <= today:
            self.clock.go(day)
            self.rng = self.chance("day", day)
            self.today_log: Dict[str, Any] = {"day": day.isoformat(), "events": [], "warnings": [], "did": {}}
            days.append(self.today_log)
            if day == start or day.day == 1:
                usual.update(self.month(n, day))
                n += 1
            works = day.weekday() != 6
            closed = bool(self.closed_until and day < self.closed_until)
            if day < today:
                for number, e in enumerate(events):
                    if start + dt.timedelta(days=e.day) == day:
                        self.strikes(e, number)
                for job in sorted((j for j in self.later if j[0] <= day), key=lambda j: j[:2]):
                    self.later.remove(job)
                    job[2]()
                for buyer, sku, qty in [*usual.get(day, []), *((b, s, q) for d, b, s, q in self.extra if d == day)]:
                    if buyer not in self.left_us:
                        self.take_order(buyer, sku, round(qty * self.bigger.get(buyer, 1.0)), 8)
            self.look_ahead()
            if day < today and works:
                self.dry = set()
                if self.way == PLANNER:
                    self.buy_as_planned(self.seen)
                    work = self.planner.production(*self.k)
                    self.overtime(sum(o["rest_value"] for o in work["orders"]), "the plan shows orders that can't be ready in time")
                    self.make_as_planned(self.planner.production(*self.k) if self.longer else work)
                else:
                    if day.weekday() == 0:
                        self.used = self.use_of(self.monthly, day)
                        for key in SUPPLIERS:
                            self.buy(key)
                    self.overtime(sum(ln["left"] * ln["price"] for ln in self.open_lines() if (ln["promised_date"] or "9") < day.isoformat()), "orders are late")
                    self.make_as_before()
                if not closed:
                    self.dispatch()
            if day < today and (day + dt.timedelta(days=1)).day == 1:
                self.rng = self.chance("month end", day)
                self.month_end()
                for sku in self.monthly:
                    sold = self.app.db.fetchone("SELECT SUM(CAST(l.qty AS REAL)) AS q FROM sales_order_lines l JOIN sales_orders o ON o.tenant_id = l.tenant_id AND o.id = l.order_id WHERE l.tenant_id = ? AND l.item_id = ? AND o.status <> 'cancelled' AND o.order_date >= ?", (self.tid, self.items[sku], day.replace(day=1).isoformat()))["q"]
                    self.monthly[sku] = max(80, round((self.monthly[sku] + float(sold or 0)) / 2))
            self.today_log["figures"] = self.figures()
            self.today_log["out"] = sorted(s for s in self.cost if s[:2] in ("RM", "PK") and s not in ("RM-PET", "RM-SIL") and self.free(s) + self.inside(s) < self.a_day(s))
            tell(f"{day:%d %b}")
            day += dt.timedelta(days=1)
        return {"days": days, **self.result(days, start, today)}

    def inside(self, sku: str) -> float:
        """What is already in half-finished rolls. Film that has been coated is not missing."""
        return sum(self.free(jumbo) * recipe[1].get(sku, 0.0) for jumbo, recipe in COATING.items())

    def a_day(self, sku: str) -> float:
        """What is used in a working day, by the planner's own figures. Less than this, half-finished rolls included, counts as run out."""
        row = next((r for r in self.seen["materials"] if r["id"] == self.items[sku]), None)
        return row["per_month"] / 26 if row else 0.0

    # ── How it went ───────────────────────────────────────────────────────
    def result(self, days: List[Dict[str, Any]], start: Any, today: Any) -> Dict[str, Any]:
        t = self.totals
        still = [ln for ln in self.open_lines() if (ln["promised_date"] or "9") < today.isoformat()]
        late_days = t["late_days"] + sum(ln["left"] * ln["price"] * (today - dt.date.fromisoformat(ln["promised_date"][:10])).days for ln in still)
        late, sent = t["late"] + sum(ln["left"] * ln["price"] for ln in still), t["sent"] + sum(ln["left"] * ln["price"] for ln in still)
        mean = lambda key: sum(d["figures"][key] for d in days) / len(days)  # noqa: E731
        stock = sum(mean(k) for k in ("raw", "half", "finished"))
        words = {"days": lambda v: f"{v:.0f} days", "rolls": lambda v: f"{v:,.0f} rolls", "rupees": lambda v: f"₹{v:,.0f}", "percent": lambda v: f"{v:.1f}%", "chance": lambda v: f"{v:.0f}%"}
        say = lambda x, key: "–" if x[key] is None else words[x["words"]](x[key])  # noqa: E731
        return {
            "way": self.way,
            "totals": {"sent": round(t["sent"]), "rolls": round(t["rolls"]), "on_time": 1 - late / sent if sent else 1.0, "late_value": round(late), "late_days": round(late_days / late, 1) if late else 0.0, "made": round(t["made"]), "rejected": round(t["rejected"]),
                       "changeovers": round(t["changeovers"]), "lost_hours": round(t["lost_minutes"] / 60, 1), "busy": {c: round(t[f"busy_{c}"] / t[f"minutes_{c}"], 3) if t[f"minutes_{c}"] else 0.0 for c in ("COAT", "SLIT")}, "orders": round(t["orders"]), "overtime": round(t["overtime"]),
                       "stock": round(stock), **{k: round(mean(k)) for k in ("raw", "half", "finished", "cash", "owed")}, "cash_low": min(d["figures"]["cash"] for d in days), "cash_end": days[-1]["figures"]["cash"], "worth_end": sum(days[-1]["figures"][k] * (-1 if k == "owe" else 1) for k in ("cash", "raw", "half", "finished", "owed", "owe")), "days_out": sum(1 for d in days if d["out"])},
            "learned": [{**{k: x[k] for k in ("event", "began", "belief", "truth", "noticed")}, "before": say(x, "before"), "now": say(x, "now")} for x in self.tracks],
            "score": simulation.score(days, self.bands, [{"day": e["day"], "materials": [[self.sku[i], w] for i, w in e["materials"]]} for e in self.expected_out]),
        }


def starts_on(today: Any) -> Any:
    """The first day of the month three months back."""
    month = today.year * 12 + today.month - 1 - 3
    return today.replace(year=month // 12, month=month % 12 + 1, day=1)


def play(db_path: str, way: str, seed: int, today: Any, start: Any, tell: bool = False) -> Dict[str, Any]:
    clock = Clock()
    if today <= clock.real_date.today():
        clock.limit = clock.now
    numbers = random.Random(f"ids {seed}")  # record numbers decide between equals, so the same seed has to give the same ones
    with clock, mock.patch("uuid.uuid4", lambda: uuid.UUID(int=numbers.getrandbits(128), version=4)):
        clock.go(start - dt.timedelta(days=31 * MONTHS))
        app = ERPApplication(AppConfig.from_env(db_path=db_path))
        life = Life(app, clock, seed, way)
        with app.db.transaction(life.tid):
            life.run(start)
            found = life.live(start, today, (lambda text: print(f"  {text}", end="\r", flush=True)) if tell else (lambda text: None))
        books = {"balanced": bool(life.fin.trial_balance(*life.k)["balanced"]), "stock_account": float(life.fin.get_account_balance(*life.k, "1200")["balance"]), "stock_value": round(sum(float(i["stock_value"]) for i in life.inv.list_items(*life.k)), 2)}
        app.db.close()
    return {**found, "books": books}


def _apart(db_path: str, way: str, seed: int, today: str, start: str) -> Dict[str, Any]:
    """`play` in a process of its own. Dates go there as text, because the clock of this process is already being moved."""
    return play(db_path, way, seed, dt.date.fromisoformat(today), dt.date.fromisoformat(start))


def build(db_path: str, seed: int = SEED, today: Any = None, start: Any = None, tell: bool = False) -> Dict[str, Any]:
    if os.path.exists(db_path):
        raise SystemExit(f"{db_path} already exists. Delete it or choose another path with --db.")
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    today = today or dt.date.today()
    start = start or starts_on(today)
    try:
        with tempfile.TemporaryDirectory() as folder, multiprocessing.get_context("spawn").Pool(1) as pool:
            old = pool.apply_async(_apart, (os.path.join(folder, "old.db"), OLD, seed, today.isoformat(), start.isoformat()))  # only its figures are kept
            new = play(db_path, PLANNER, seed, today, start, tell)
            before = old.get()
        app = ERPApplication(AppConfig.from_env(db_path=db_path))
        company = app.tenancy.ensure_default_company("default")["id"]
        record = {"seed": seed, "from": start.isoformat(), "to": today.isoformat(), "planner": new, "old": {**before, "days": [{"day": d["day"], "figures": d["figures"], "out": d["out"]} for d in before["days"]]}}
        app.services["planning"].save_simulation("default", company, record)
        app.db.close()
    except BaseException:
        for end in ("", "-wal", "-shm"):  # only what this run made: the file did not exist before
            if os.path.exists(db_path + end):
                os.remove(db_path + end)
        raise
    return record


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Play three months of the demo tape maker day by day, in a new database")
    parser.add_argument("--db", default="./data/demo/tapes-simulation.db")
    parser.add_argument("--seed", type=int, default=SEED, help="Another number gives other troubles on other days")
    args = parser.parse_args(argv)
    print("Playing three months twice, the old way and the planner's way. This takes a few minutes.")
    r = build(args.db, args.seed, tell=True)
    for key in ("old", "planner"):
        t = r[key]["totals"]
        print(f"{'Old way' if key == 'old' else 'Planner'}: {t['on_time']:.0%} sent on time, stock worth ₹{t['stock']:,} on average, lowest cash ₹{t['cash_low']:,}, {t['changeovers']} changeovers, books balance: {r[key]['books']['balanced']}")
    print("Sign in with " + PEOPLE[0][1].replace("navrang", "chipkavi") + f"\nPassword: {PASSWORD}\nStart it: python3 erp_cli.py serve --db {args.db} --port 8092 --host 127.0.0.1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
