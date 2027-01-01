"""Turns open orders, expected sales and minimum stock into jobs for the machines, and the best order of those jobs into words."""
from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from packages.core.utils import round_qty, to_decimal
from packages.modules.planning import chance, sequence
from packages.modules.po_automation.planner import long_date
from packages.modules.planning.sequence import Centre, Job, Shop

DAYS = 28            # orders and expected sales this far ahead are planned
CALENDAR = 400       # the last job may finish long after that
WORTH_IT = 4         # a run for stock takes in the coming weeks until it lasts this many times its changeover
OPEN = ("draft", "released", "in_progress")
ASKED = "order:asked"
ROUNDS = 4           # times the plan is made again to use material that is there
WHOLE = ("PCS", "NOS", "ROLL", "BOX")
SMALL = 1e-6
NO_LOSS: Dict[str, Any] = {"rate": 0.0, "material": 1.0, "runs": 0}


class Need(NamedTuple):
    day: int
    rank: int            # on the same day: 0 customers, 1 work that waits, 2 expected sales, 3 minimum stock
    qty: float
    user: str            # job that uses it, or the key of an order or of stock


class Batch(NamedTuple):
    id: str              # its last job
    first: str
    left: float


class ProductionMixin:
    """What to run on each machine, in which order, and what can't be ready in time."""

    db: Any
    services: Dict[str, Any]
    inventory: Any
    manufacturing: Any
    plan: Any
    _usage: Any
    _weekly: Any
    _is_large: Any

    # ── What is really thrown away ─────────────────────────────────────────
    def losses(self, tid: str, cid: str) -> Dict[str, Dict[str, Any]]:
        """For each made item, from the work orders finished in the last year: the share rejected, and material used against the recipe."""
        since = (dt.date.today() - dt.timedelta(days=365)).isoformat()
        rows: Dict[str, Dict[str, Any]] = {}
        for wo in self.db.fetchall("SELECT id, item_id, qty_received, qty_rejected FROM mfg_work_orders WHERE tenant_id = ? AND company_id = ? AND status IN ('completed', 'closed') AND created_at >= ?", (tid, cid, since)):
            rows[wo["id"]] = {"item": wo["item_id"], "good": float(wo["qty_received"]), "bad": float(wo["qty_rejected"]), "cards": 0.0, "used": 0.0, "planned": 0.0, "why": defaultdict(float)}
        for c in self.db.fetchall("SELECT wo_id, qty_rejected FROM mfg_job_cards WHERE tenant_id = ? AND company_id = ?", (tid, cid)):
            if c["wo_id"] in rows:
                rows[c["wo_id"]]["cards"] += float(c["qty_rejected"])
        for m in self.db.fetchall("SELECT m.wo_id, m.qty_required, m.qty_issued, m.std_unit_cost FROM mfg_wo_materials m JOIN mfg_work_orders w ON w.tenant_id = m.tenant_id AND w.id = m.wo_id WHERE m.tenant_id = ? AND w.company_id = ?", (tid, cid)):
            if m["wo_id"] in rows:
                rows[m["wo_id"]]["used"] += float(m["qty_issued"]) * float(m["std_unit_cost"])
                rows[m["wo_id"]]["planned"] += float(m["qty_required"]) * float(m["std_unit_cost"])
        out: Dict[str, Dict[str, Any]] = {}
        by_item: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in rows.values():
            by_item[r["item"]].append(r)
        for item, runs in by_item.items():
            good, bad = sum(r["good"] for r in runs), sum(max(r["bad"], r["cards"]) for r in runs)
            used, planned = sum(r["used"] for r in runs), sum(r["planned"] for r in runs)
            enough = len(runs) >= 3 and planned > 0 and used > 0
            out[item] = {"rate": sequence.reject_rate(good, bad, len(runs)), "material": min(1.5, max(0.8, used / planned)) if enough else 1.0, "runs": len(runs), "good": good, "rejected": bad, "extra_cost": used - planned if enough else 0.0}
        return out

    # ── The plan ───────────────────────────────────────────────────────────
    def production(self, tid: str, cid: str) -> Dict[str, Any]:
        plan = self.plan(tid, cid)
        today = dt.date.fromisoformat(plan["today"])
        products = {r["id"]: r for r in plan["products"]}
        rows = {**products, **{r["id"]: r for r in plan["materials"]}}
        works = [w for w in self.manufacturing.list_work_orders(tid, cid) if w["status"] in OPEN]
        facts = self.manufacturing.planning_facts(tid, cid, sorted({*products, *(w["item_id"] for w in works)}), weeks=1)
        losses = self.losses(tid, cid)
        usage = self._usage(facts, losses)
        found = _Builder(self, tid, cid, today, rows, facts, losses, usage, works).build()
        centres = self._centres(tid, cid, facts, today)
        listed = self.manufacturing.list_changeovers(tid, cid)
        items = facts["items"]
        setup = {
            "families": [{"item_id": i, "name": f["name"], "family": found.family.get(i, "")} for i, f in sorted(items.items(), key=lambda p: p[1]["name"]) if f["steps"]],
            "changeovers": [{"centre": c["work_center_id"], "centre_name": centres[c["work_center_id"]].name, "from": c["from_family"], "to": c["to_family"], "minutes": float(c["minutes"])} for c in listed["changeovers"] if c["work_center_id"] in centres],
            "centres": [{"id": k, "name": c.name} for k, c in centres.items()],
        }
        out = {"today": plan["today"], "days": DAYS, "setup": setup, "waste": self._waste(items, losses, rows), "machines": [], "plans": [], "orders": [], "buy": [], "problem": ""}
        if not found.jobs:
            return out
        try:
            shop = Shop(found.jobs, centres)
        except sequence.NoTime as exc:
            return {**out, "problem": str(exc)}
        best = shop.best()
        plans = [("Suggested", shop.describe(best)), ("In order of date", shop.describe(shop.by_date()))]
        once = shop.campaigns()
        if shop.run(once) is not None:  # impossible when a part is made on the same machine after the product that needs it
            plans.append(("Each family once", shop.describe(once)))
        times = plans[0][1]["times"]
        orders = found.orders(shop, times, centres, usage)
        def wait(p: Dict[str, Any]) -> Dict[str, float]:
            late = sum(shop.jobs[k].promised for k, t in p["times"].items() if shop.late(shop.jobs[k], t[1]))
            return {"late_value": late, "late_days": p["waits"] / late if late else 0.0}
        out["plans"] = [{**wait(p), "name": name, "changeovers": sum(p["changes"].values()), "minutes": sum(p["lost"].values()), "minutes_cost": p["lost_cost"], "early": p["early"], "cost": p["cost"], "late": len({shop.jobs[k].item for k, t in p["times"].items() if shop.jobs[k].promised and shop.late(shop.jobs[k], t[1])})} for name, p in plans]
        first = shop.goes_first(best)
        out["machines"] = [{"id": c, "name": centres[c].name, "machines": centres[c].units, "changeovers": plans[0][1]["changes"].get(c, 0), "minutes": plans[0][1]["lost"].get(c, 0.0),
                            "full": self._full(shop, c, keys), "runs": found.runs(shop, times, c, keys, first)} for c, keys in sorted(best.items(), key=lambda p: centres[p[0]].name if p[0] else "") if c]
        return {**out, "orders": orders, "buy": found.buying()}

    def promise(self, tid: str, cid: str, item_id: str, qty: float, needed_by: str = "") -> Dict[str, Any]:
        """The first honest date for something a customer asks about: after the promises you already made, with the machine time, stock and material they leave."""
        plan = self.plan(tid, cid)
        today = dt.date.fromisoformat(plan["today"])
        rows = {r["id"]: r for r in [*plan["products"], *plan["materials"]]}
        works = [w for w in self.manufacturing.list_work_orders(tid, cid) if w["status"] in OPEN]
        facts = self.manufacturing.planning_facts(tid, cid, sorted({item_id, *(r["id"] for r in plan["products"]), *(w["item_id"] for w in works)}), weeks=1)
        item = facts["items"][item_id]
        if not item["has_recipe"]:
            if item["supply_type"] != "buy":
                return {"ok": False, "why": f"{item['name']} is made by you, but has no recipe yet. Add one under Manufacturing, and the date and cost are worked out here"}
        losses = self.losses(tid, cid)
        usage = self._usage(facts, losses)
        found = _Builder(self, tid, cid, today, rows, facts, losses, usage, works, (item_id, qty)).build()
        centres = self._centres(tid, cid, facts, today)
        try:
            shop = Shop(found.jobs, centres)
            # The plan for the promises you already made comes first. What is asked about goes where it holds up nobody.
            extra = shop.only_for(ASKED)
            order = Shop([j for j in found.jobs if j.id not in extra], centres).best()
        except sequence.NoTime as exc:
            return {"ok": False, "why": str(exc)}
        times = shop.run(shop.fit_in(order, extra)) or {}
        parts = [j for j in shop.jobs.values() if j.delivery and j.item == ASKED]
        ends = {j.id: times[j.id][1] for j in parts}
        last = max(parts, key=lambda j: ends[j.id], default=None)
        stock = found.lines[ASKED].get("stock", 0.0)
        ready = 0 if not last else int(ends[last.id]) if not item["has_recipe"] else max(0, int(ends[last.id] - sequence.EPS))  # goods that are bought come in the morning
        orders = self.services.get("po_automation")
        ready += int(orders.settings(tid, cid)["pack_days"]) if orders else 0
        while not facts["is_working"](found.iso(ready)) and ready < CALENDAR:
            ready += 1
        why = []
        if last:
            batch = found.info[last.id]["batch"]
            material = found.material_wait(batch, times)
            if material:
                why.append(f"It waits for {material}")
            centre = shop.jobs[batch].centre
            ahead = sum(shop.jobs[k].minutes + t[2] for k, t in times.items() if shop.jobs[k].centre == centre and t[1] <= times[batch][0] + sequence.EPS and ASKED not in found.users[k]) if centre else 0.0
            if ahead >= 60 and not material:
                why.append(f"{centres[centre].name} has {round(ahead / 60)} hours of other work first")
            why.append(f"The last of it is made by {long_date(found.finish_day(ends[last.id]))}")
        day = found.iso(ready)
        return {"ok": True, "ready": day, "from_stock": stock, "in_time": day <= needed_by if needed_by else None, "held_up": why, "unit_cost": float(item["standard_cost"])}

    @staticmethod
    def _full(shop: Shop, centre: str, keys: List[str]) -> float:
        """Work for the coming four weeks against the working hours in them."""
        c = shop.centres[centre]
        free = sum(c.minutes[:DAYS]) * max(1, c.units)
        return sum(shop.jobs[k].minutes for k in keys) / free if free else 0.0

    def _centres(self, tid: str, cid: str, facts: Dict[str, Any], today: dt.date) -> Dict[str, Centre]:
        changes: Dict[str, Dict[Tuple[str, str], float]] = defaultdict(dict)
        for c in self.manufacturing.list_changeovers(tid, cid)["changeovers"]:
            changes[c["work_center_id"]][(c["from_family"], c["to_family"])] = float(c["minutes"])
        family = {f["item_id"]: f["family"] for f in self.manufacturing.list_changeovers(tid, cid)["families"]}
        rates = {w["id"]: (float(w["labour_rate"]) + float(w["machine_rate"]) + float(w["overhead_rate"])) / 60 for w in self.db.fetchall("SELECT id, labour_rate, machine_rate, overhead_rate FROM mfg_work_centers WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        last: Dict[str, str] = {}
        for r in self.db.fetchall("SELECT j.work_center_id, w.item_id FROM mfg_job_cards j JOIN mfg_work_orders w ON w.tenant_id = j.tenant_id AND w.id = j.wo_id WHERE j.tenant_id = ? AND j.company_id = ? AND j.started_at IS NOT NULL ORDER BY j.started_at, j.jc_no", (tid, cid)):
            last[r["work_center_id"]] = r["item_id"]
        dates = [today + dt.timedelta(days=n) for n in range(CALENDAR)]
        return {k: Centre(c["name"], int(c["units"]), [0.0 if d.isoformat() in facts["holidays"] else float(c["by_weekday"][d.isoweekday()]) / max(1, int(c["units"])) for d in dates], rates.get(k, 0.0),
                          (last.get(k, ""), family.get(last.get(k, ""), "")), changes[k]) for k, c in facts["centres"].items()}

    @staticmethod
    def _waste(items: Dict[str, Any], losses: Dict[str, Dict[str, Any]], rows: Dict[str, Any]) -> List[Dict[str, Any]]:
        out = []
        for i, r in losses.items():
            if i in items and (r["rejected"] or abs(r["extra_cost"]) >= 1):
                cost = r["rejected"] * float(items[i]["standard_cost"])
                out.append({"id": i, "name": items[i]["name"], "uom": items[i]["uom"], "runs": r["runs"], "good": r["good"], "rejected": r["rejected"], "rate": r["rejected"] / (r["good"] + r["rejected"]) if r["good"] + r["rejected"] else 0.0,
                            "used": r["rate"] > 0, "start": 1000 / (1 - r["rate"]), "material": r["material"], "cost": cost + max(0.0, r["extra_cost"])})
        return sorted(out, key=lambda r: -r["cost"])


class _Builder:
    """Walks down the recipes and hands out stock, open work orders and goods on the way to whoever needs them first. What is short becomes jobs."""

    def __init__(self, svc: Any, tid: str, cid: str, today: dt.date, rows: Dict[str, Any], facts: Dict[str, Any], losses: Dict[str, Any], usage: Dict[str, Any], works: List[Dict[str, Any]], ask: Optional[Tuple[str, float]] = None) -> None:
        self.svc, self.tid, self.cid, self.today = svc, tid, cid, today
        self.rows, self.facts, self.items, self.losses, self.usage, self.works = rows, facts, facts["items"], losses, usage, works
        self.family = {f["item_id"]: f["family"] for f in svc.manufacturing.list_changeovers(tid, cid)["families"]}
        self.price = {i["id"]: float(i["selling_price"] or 0) for i in svc.inventory.list_items(tid, cid)}
        self.ask = ask
        self.cuts: Dict[str, Set[float]] = defaultdict(set)   # item: where in the coming quantity a new batch starts
        self.able: Dict[Tuple[str, float], float] = {}        # batch: day from which it has everything that is not bought for it
        self._start()

    def _start(self) -> None:
        self.jobs: List[Job] = []
        self.after: Dict[str, Set[str]] = defaultdict(set)
        self.ready: Dict[str, float] = defaultdict(float)
        self.waits: Dict[str, str] = {}
        self.needs: Dict[str, List[Need]] = defaultdict(list)
        self.batches: Dict[str, List[Batch]] = defaultdict(list)
        self.lines: Dict[str, Dict[str, Any]] = {}
        self.info: Dict[str, Dict[str, Any]] = {}
        self.users: Dict[str, Set[str]] = defaultdict(set)  # batch: what it is for
        self.bought: Dict[str, float] = defaultdict(float)
        self.ahead: Dict[str, float] = defaultdict(float)  # made for those earlier in line
        self.count = 0
        self.planned: Dict[str, float] = defaultdict(float)   # item: how much is in batches that are not work orders yet
        self.place: Dict[str, Tuple[str, float]] = {}         # first job of such a batch: its item, and where in that quantity it starts
        self.parts: Dict[str, Dict[str, List[Tuple[Any, float]]]] = defaultdict(lambda: defaultdict(list))  # job: part: the day it is there or the batch it comes from, and how much

    def day(self, iso: str) -> int:
        return max(0, (dt.date.fromisoformat(iso[:10]) - self.today).days)

    def build(self) -> "_Builder":
        """Plan, see which batches would wait for a part of their material, and plan again with those batches divided."""
        self._plan()
        for _ in range(ROUNDS):
            if not self._divide():
                break
            self._start()
            self._plan()
        self.jobs = [j._replace(after=tuple(sorted(self.after[j.id])), ready=self.ready[j.id]) for j in self.jobs]
        return self

    def _divide(self) -> bool:
        """Work that can start with what is there doesn't wait for the last of its material. True when that changes anything."""
        last: Dict[str, float] = {}

        def full(job: str) -> float:  # the day on which everything for it is there
            if job not in last:
                last[job] = max([0.0, *(there(source) for rows in self.parts[job].values() for source, _ in rows), *(full(j) for j in self.after[job] if j in self.place or j in self.info)])
            return last[job]

        def there(source: Any) -> float:
            return full(source) if isinstance(source, str) else float(source)
        before = (dict(self.able), {k: set(v) for k, v in self.cuts.items()})
        for job, (item, start) in self.place.items():
            parts = {p: [(there(source), qty) for source, qty in rows] for p, rows in self.parts[job].items()}
            made = [day for p, rows in parts.items() if self.items[p]["has_recipe"] for day, _ in rows]
            self.able[item, start] = max(made, default=0.0)
            whole = full(job)
            good, batch = self.info[job]["good"], self.info[job]
            for day in sorted({day for rows in parts.values() for day, _ in rows}):
                share = min(sum(q for d, q in rows if d <= day) / sum(q for _, q in rows) for rows in parts.values())
                some = self._lot_below(item, share * good)
                if whole - day >= 1 and some >= max(self._worth_it(item), SMALL) and some < good - SMALL and not batch["number"]:
                    self.cuts[item].add(round(start + some, 4))
                    break
        return before != (self.able, {k: set(v) for k, v in self.cuts.items()})

    def _lot_below(self, item: str, qty: float) -> float:
        """The most that can be made with material for `qty`, in lots that are allowed."""
        if self.items[item]["uom"] in WHOLE:
            qty = float(math.floor(qty + SMALL))
        if qty <= SMALL:
            return 0.0
        up = float(self.items[item]["lot"](round_qty(to_decimal(str(round(qty, 4))))))
        down = qty - (up - qty)  # one lot rule further down: whole packs, or the smallest quantity
        for guess in (qty, down, 2 * qty - up):
            if 0 < guess <= qty + SMALL and abs(float(self.items[item]["lot"](round_qty(to_decimal(str(round(guess, 4)))))) - guess) <= 1e-3:
                return guess
        return 0.0

    def _plan(self) -> None:
        self._work_in_hand()
        self._customers()
        if self.ask:  # the last in line for stock and material
            item, qty = self.ask
            self.lines[ASKED] = {"order": "", "customer": "", "item": item, "qty": qty, "price": 0.0, "due": 0, "dated": True, "overdue": False, "firm": False}
            self.needs[item].append(Need(DAYS, 4, qty, ASKED))
        for item in self._top_down():
            self._share_out(item)

    def _top_down(self) -> List[str]:
        """Every item after everything that uses it."""
        depth: Dict[str, int] = {}

        def below(item: str) -> int:
            if item not in depth:
                depth[item] = 1 + max((below(p) for p, _ in self.facts["materials"](item, to_decimal(1000))), default=-1)
            return depth[item]
        return sorted(self.items, key=lambda i: (-below(i), self.items[i]["name"]))

    # ── Where the needs come from ──────────────────────────────────────────
    def _work_in_hand(self) -> None:
        m = self.svc.manufacturing
        for w in sorted(self.works, key=lambda w: (w["due_date"], w["wo_no"])):
            planned, item = float(w["qty_planned"]), w["item_id"]
            left = planned - float(w["qty_received"]) - float(w["qty_rejected"])
            if left <= SMALL:
                continue
            if w["status"] == "draft":
                steps = [(s["name"], None if int(s["is_subcontract"] or 0) else s["work_center_id"], float(s["run_minutes"]) * planned, float(s["setup_minutes"])) for s in m._ops(self.tid, w["routing_id"])]
                uses = [(p, float(q)) for p, q in self.facts["materials"](item, to_decimal(planned))]
            else:
                steps = []
                for c in m._rows("mfg_job_cards", self.tid, "seq", wo_id=w["id"]):
                    if c["status"] in ("completed", "cancelled"):
                        continue
                    run = float(c["run_minutes"]) * planned
                    done = (float(c["qty_good"]) + float(c["qty_rejected"])) / planned
                    started = c["status"] in ("running", "paused")
                    steps.append((c["name"], None if int(c["is_subcontract"] or 0) else c["work_center_id"], run * max(0.0, 1 - done), 0.0 if started else max(0.0, float(c["std_minutes"]) - run)))
                uses = [(r["item_id"], float(r["qty_required"]) - float(r["qty_issued"])) for r in m._rows("mfg_wo_materials", self.tid, wo_id=w["id"])]
            self._batch(item, left, left, steps, uses, self.day(w["due_date"]), w["wo_no"])

    def _customers(self) -> None:
        lines = self.svc.db.fetchall("SELECT o.order_no, o.status, o.customer_id, o.non_cancellable, l.id, l.item_id, l.qty, l.delivered_qty, l.unit_price, l.promised_date, c.name FROM sales_orders o JOIN sales_order_lines l ON l.tenant_id = o.tenant_id AND l.order_id = o.id LEFT JOIN sales_customers c ON c.tenant_id = o.tenant_id AND c.id = o.customer_id "
                                     "WHERE o.tenant_id = ? AND o.company_id = ? AND o.status NOT IN ('cancelled', 'project', 'invoiced') ORDER BY o.order_no, l.id", (self.tid, self.cid))
        usual: Dict[str, List[Tuple[int, float]]] = defaultdict(list)
        for ln in lines:
            left, item = float(ln["qty"]) - float(ln["delivered_qty"]), ln["item_id"]
            if left <= SMALL or item not in self.items or not self.items[item]["has_recipe"]:
                continue
            day = self.day(ln["promised_date"]) if ln["promised_date"] else 0
            if not self.svc._is_large(ln, self.rows):
                usual[item].append((day // 7, left))
            if day >= DAYS:
                continue
            key = f"order:{ln['id']}"
            self.lines[key] = {"order": ln["order_no"], "customer": ln["name"] or "", "item": item, "qty": left, "price": float(ln["unit_price"]), "due": day, "dated": bool(ln["promised_date"]), "overdue": bool(ln["promised_date"]) and ln["promised_date"][:10] < self.today.isoformat(), "firm": bool(int(ln["non_cancellable"] or 0))}
            self.needs[item].append(Need(day, 0, left, key))
        for item, r in self.rows.items():
            if item not in self.items or not self.items[item]["has_recipe"] or not r["stocked"]:
                continue
            coming = [f"{self.today + dt.timedelta(days=31 * n):%Y-%m}" for n in range(4)]
            for week, qty in enumerate(chance.consume(self.svc._weekly(coming, r.get("sales_next") or [], self.today), usual[item])[:DAYS // 7]):
                qty = math.ceil(qty - SMALL) if self.items[item]["uom"] in WHOLE else qty
                if qty > SMALL:
                    self.needs[item].append(Need(7 * week, 2, qty, f"sales:{item}:{week}"))
            if r["minimum"] > SMALL:
                self.needs[item].append(Need(6, 3, math.ceil(r["minimum"]) if self.items[item]["uom"] in WHOLE else r["minimum"], f"keep:{item}"))

    # ── Who gets what ──────────────────────────────────────────────────────
    def _share_out(self, item: str) -> None:
        needs = sorted(self.needs[item], key=lambda n: (n.day, n.rank, n.user))
        if not needs:
            return
        f = self.items[item]
        stock = float(f["on_hand"])
        if not f["has_recipe"]:
            return self._from_suppliers(item, needs, stock)
        made = self.batches[item]
        short: List[Need] = []
        for n in needs:
            took = min(max(stock, 0.0), n.qty)
            stock -= took
            left = n.qty - took
            if n.user in self.lines:
                self.lines[n.user]["stock"] = took
            elif took > SMALL and n.user in self.info:
                self.parts[n.user][item].append((0.0, took))
            left = self._from_batches(made, n, left)
            if left > SMALL:
                short.append(n._replace(qty=left))
        while short:
            start_at = round(self.planned[item], 4)
            until = min((c for c in self.cuts[item] if c > start_at + 1e-3), default=math.inf)
            size, group, room, least = 0.0, [], min(self._a_day(item), until - start_at), self._worth_it(item)
            while short and (not group or short[0].day == group[0].day or (short[0].rank >= 2 and size < least)) and size < room - SMALL:
                n = short.pop(0)
                part = min(n.qty, room - size)
                group.append(n._replace(qty=part))
                size += part
                if n.qty - part > SMALL:
                    short.insert(0, n._replace(qty=n.qty - part))
            good = max(size, float(f["lot"](round_qty(to_decimal(str(round(size, 4)))))))
            rate = self.losses.get(item, NO_LOSS)["rate"]
            start = good / (1 - rate)
            if f["uom"] in WHOLE:
                start = math.ceil(start - SMALL)
            steps = [(s["name"], None if int(s["is_subcontract"] or 0) else s["work_center_id"], float(s["run_minutes"]) * start, float(s["setup_minutes"])) for s in f["steps"]]
            extra = self.losses.get(item, NO_LOSS)["material"]
            uses = [(p, float(q) * extra) for p, q in self.facts["materials"](item, to_decimal(str(round(start, 4))))]
            made.append(self._batch(item, start, good, steps, uses, group[0].day, ""))
            self.place[made[-1].first] = (item, start_at)
            self.planned[item] = start_at + good
            for n in group:
                self._from_batches(made, n, n.qty)
            rest = []
            for n in short:  # what the lot rule makes too much is for the next in line
                left = self._from_batches(made, n, n.qty)
                if left > SMALL:
                    rest.append(n._replace(qty=left))
            short = rest

    def _worth_it(self, item: str) -> float:
        """The least to make for stock in one run, so that the changeover doesn't take more time than it is worth."""
        return max((WORTH_IT * float(s["setup_minutes"]) / float(s["run_minutes"]) for s in self.items[item]["steps"] if s["work_center_id"] and float(s["run_minutes"]) > 0), default=0.0)

    def _a_day(self, item: str) -> float:
        """The most that is made in one batch: a day's work on its slowest step."""
        slowest = 0.0
        for s in self.items[item]["steps"]:
            c = self.facts["centres"].get(s["work_center_id"])
            if c and not int(s["is_subcontract"] or 0):
                day = max((float(v) for v in c["by_weekday"].values()), default=0.0) / max(1, int(c["units"]))
                if day > 0:
                    slowest = max(slowest, float(s["run_minutes"]) / day)
        return max(1.0, math.floor(1 / slowest)) if slowest else 1e12

    def _from_batches(self, made: List[Batch], n: Need, left: float) -> float:
        for i, b in enumerate(made):
            take = min(b.left, left)
            if take <= SMALL:
                continue
            made[i] = b._replace(left=b.left - take)
            left -= take
            self.users[b.id].add(n.user)
            self._hand_over(b.id, n, take)
        return left

    def _empty(self, item: str) -> int:
        """The day the shelf is really empty: the store, minimum included, and all that is made for those earlier in line are used up."""
        left = float(self.items[item]["on_hand"]) + self.ahead[item]
        use: Dict[int, float] = defaultdict(float)
        for n in self.needs[item]:
            for day in range(7) if n.rank == 2 else (0,) if n.rank < 2 else ():
                use[n.day + day] += n.qty / (7 if n.rank == 2 else 1)
        usual = sum(n.qty for n in self.needs[item] if n.rank == 2) / DAYS
        for day in range(CALENDAR):
            left -= use[day] if day < DAYS else usual
            if left < -SMALL:
                return day
        return CALENDAR

    def _hand_over(self, batch: str, n: Need, qty: float) -> None:
        empty = self._empty(self.info[batch]["item"]) if n.rank in (2, 3) else None
        self.ahead[self.info[batch]["item"]] += qty
        if n.user in self.info:  # a job that uses it
            self.after[n.user].add(batch)
            self.parts[n.user][self.info[batch]["item"]].append((batch, qty))
            self.info[n.user]["for"].add(batch)
            return
        self.count += 1
        key = f"{n.user}#{self.count}"
        item = self.info[batch]["item"]
        price = self.lines[n.user]["price"] if n.user in self.lines else self.price.get(item, 0.0)
        margin = max(0.0, price - self._material_cost(item))
        a_day = max((sum(x.qty for x in self.needs[item] if x.rank == 2) / DAYS), SMALL)
        job = Job(key, n.user, due=n.day, delivery=True)
        if n.user in self.lines:
            job = job._replace(due=self.lines[n.user]["due"])
            value = qty * price
            job = job._replace(promised=value, missed=self.lines[n.user]["overdue"]) if self.lines[n.user]["dated"] else job._replace(at_risk=value * sequence.INTEREST / 365)
        else:  # sales of a day are at risk once the shelf is empty, and half as often when only the minimum is touched
            job = job._replace(at_risk=margin * min(qty, a_day) if self.price.get(item) else 0.0, empty=empty)
        self.after[key].add(batch)
        self.info[key] = {"item": item, "qty": qty, "for": set(), "name": "", "batch": batch}
        self.jobs.append(job)

    def _material_cost(self, item: str) -> float:
        return sum(q * float(self.items[p]["standard_cost"]) for p, q in self.usage.get(item, {}).items() if not self.items[p]["has_recipe"])

    def _batch(self, item: str, start: float, good: float, steps: List[Tuple[str, Optional[str], float, float]], uses: List[Tuple[str, float]], due: int, number: str) -> Batch:
        f = self.items[item]
        ids = []
        for n, (name, centre, minutes, setup) in enumerate(steps or [("", None, 0.0, 0.0)]):
            self.count += 1
            key = f"job:{self.count:05d}"
            centre = centre if centre in self.facts["centres"] else None
            self.jobs.append(Job(key, item, centre or "", minutes, setup, self.family.get(item, ""), wait=0.0 if centre else float(max(1, f["lead_time_days"]))))
            self.info[key] = {"item": item, "qty": start, "good": good, "name": name, "number": number, "for": set()}
            if ids:
                self.after[key].add(ids[-1])
            ids.append(key)
        last = self.jobs[-1]
        self.jobs[-1] = last._replace(worth=good * float(f["standard_cost"]))
        for part, qty in uses:
            if qty > SMALL and part in self.items:
                self.needs[part].append(Need(due, 1, qty, ids[0]))
        batch = Batch(ids[-1], ids[0], good)
        if number:
            self.batches[item].append(batch)
        return batch

    def _from_suppliers(self, item: str, needs: List[Need], stock: float) -> None:
        coming = sorted((self.day(d), float(q)) for d, q, _ in self.items[item]["supply"])
        row = self.rows.get(item)
        lead = math.ceil(row["supply"]["days"] if row else self.items[item]["lead_time_days"])
        # Work that waits for something else as well doesn't keep this material from work that could use it now.
        needs = sorted(needs, key=lambda n: max(float(n.day), self.able.get(self.place.get(n.user, ("", 0.0)), 0.0)))
        for n in needs:
            if n.user == ASKED:  # goods that are bought and sold as they are
                self.info[ASKED] = {"item": item, "qty": n.qty, "batch": ASKED, "for": set()}
                self.jobs.append(Job(ASKED, ASKED, due=0, delivery=True))
                self.lines[ASKED]["stock"] = min(max(stock, 0.0), n.qty)
            elif n.user not in self.info:
                continue
            left = n.qty - min(max(stock, 0.0), n.qty)
            if left < n.qty:
                self.parts[n.user][item].append((0.0, n.qty - left))
            stock = max(0.0, stock - n.qty)
            ready = 0.0
            while left > SMALL and coming:
                day, qty = coming.pop(0)
                ready = max(1.0, day)  # goods that should have come already are counted from tomorrow
                if qty > left:
                    coming.insert(0, (day, qty - left))
                self.parts[n.user][item].append((ready, min(qty, left)))
                left -= min(qty, left)
            if left > SMALL:
                self.bought[item] += left
                ready = max(ready, lead)
                self.parts[n.user][item].append((ready, left))
            if ready > self.ready[n.user]:
                self.ready[n.user] = ready
                self.waits[n.user] = item

    # ── In words ───────────────────────────────────────────────────────────
    def iso(self, day: float) -> str:
        return (self.today + dt.timedelta(days=int(day))).isoformat()

    def finish_day(self, moment: float) -> str:
        return self.iso(max(0.0, moment - sequence.EPS))

    def _for(self, batch: str, seen: Tuple[str, ...] = ()) -> Set[str]:
        """Orders and stock a batch ends up in."""
        out: Set[str] = set()
        for user in self.users[batch]:
            if user in self.lines:
                out.add(self.lines[user]["order"])
            elif user not in self.info:
                out.add("Stock")
            elif user not in seen:
                out |= self._for(self._last_of(user), (*seen, user))
        return out

    def _last_of(self, key: str) -> str:
        """The last job of the batch a job belongs to."""
        while True:
            later = next((j.id for j in self.jobs if key in j.after and not j.delivery and self.info[j.id]["item"] == self.info[key]["item"]), None)
            if later is None:
                return key
            key = later

    def runs(self, shop: Shop, times: Dict[str, Any], centre: str, keys: List[str], first: Dict[str, str]) -> List[Dict[str, Any]]:
        """The jobs of one work centre by start time. The same item straight after itself is one run."""
        out: List[Dict[str, Any]] = []
        last: Dict[int, Dict[str, Any]] = {}
        for key in sorted(keys, key=lambda k: (times[k][0], times[k][3])):
            start, end, lost, machine = times[key]
            info, job = self.info[key], shop.jobs[key]
            f = self.items[info["item"]]
            whom = self._for(self._last_of(key))
            needed = shop.rank[key][0]
            before = last.get(machine)
            if before and before["item"] == info["item"] and before["number"] == info["number"] and before["step"] == info["name"] and self.finish_day(start) <= self.iso(before["_end"] + 1):
                before.update(qty=before["qty"] + info["qty"], minutes=before["minutes"] + job.minutes, end=self.finish_day(end), _end=end, needed=min(before["needed"] or "9999", self.iso(needed)))
                before["for"] = sorted({*before["for"], *whom})
                before["first"] = before["first"] or self._goes_first(shop, first.get(key, ""))
                continue
            run = {"item": info["item"], "name": f["name"], "uom": f["uom"], "family": job.family, "step": info["name"], "number": info["number"], "qty": info["qty"], "minutes": job.minutes, "change": lost, "machine": machine + 1, "start": self.iso(start), "end": self.finish_day(end), "_end": end,
                   "needed": self.iso(needed) if needed < CALENDAR else "", "for": sorted(whom), "first": self._goes_first(shop, first.get(key, "")), "waits": self.items[self.waits[key]]["name"] if key in self.waits and self.ready[key] >= 1 and start >= self.ready[key] - 0.01 else ""}
            last[machine] = run
            out.append(run)
        for r in out:
            del r["_end"]
            r["qty"] = round(r["qty"], 3)
        return out

    def _goes_first(self, shop: Shop, why: str) -> str:
        """Why work for stock is done before an order that is late."""
        if why == "waiting":
            return "Fills the time while a late order waits for its material"
        if why == "customer":
            return "Done now so that no other order gets later"
        job = shop.jobs.get(why)
        if not job or job.empty is None:
            return ""
        return f"Before a late order, as {self.items[self.info[why]['item']]['name']} runs out on {long_date(self.iso(job.empty))}"

    def orders(self, shop: Shop, times: Dict[str, Any], centres: Dict[str, Centre], usage: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Each open order: what is ready on its day, when the rest is, and what to leave out when the customer will not wait."""
        parts: Dict[str, List[Job]] = defaultdict(list)
        for j in shop.jobs.values():
            if j.delivery and j.item in self.lines:
                parts[j.item].append(j)
        minutes: Dict[str, Dict[str, float]] = {}
        out = []
        for key, ln in self.lines.items():
            item, f = ln["item"], self.items[ln["item"]]
            late = [j for j in parts[key] if ln["dated"] and shop.late(j, times[j.id][1])]
            rest = sum(self.info[j.id]["qty"] * (1 - self._done_by(shop, times, self.info[j.id]["batch"], ln["due"])) for j in late)
            rest = float(math.ceil(rest - SMALL)) if f["uom"] in WHOLE else rest
            ends = [times[j.id][1] for j in parts[key]]
            if item not in minutes:
                minutes[item] = self._minutes(item)
            busiest = max(minutes[item], key=lambda c: minutes[item][c], default="")
            per_unit = minutes[item].get(busiest, 0.0)
            margin = ln["price"] - self._material_cost(item)
            waits = next((w for j in late for w in [self.material_wait(self.info[j.id]["batch"], times)] if w), "")
            out.append({
                "order": ln["order"], "customer": ln["customer"], "item": item, "product": f["name"], "uom": f["uom"], "qty": ln["qty"], "stock": ln.get("stock", 0.0), "due": self.iso(ln["due"]) if ln["dated"] else "", "overdue": ln["overdue"], "firm": ln["firm"],
                "in_time": max(0.0, ln["qty"] - rest), "rest": rest, "ready": self.finish_day(max(ends)) if ends else self.today.isoformat(), "rest_value": rest * ln["price"], "per_hour": margin / per_unit * 60 if per_unit else None,
                "centre": centres[busiest].name if busiest else "", "hours": rest * per_unit / 60, "why": waits,
                "leave": [{"name": self.items[p]["name"], "uom": self.items[p]["uom"], "qty": min(q * rest, self.bought[p])} for p, q in usage.get(item, {}).items() if rest and self.bought.get(p, 0.0) > SMALL],
            })
        return sorted(out, key=lambda o: (o["due"] or "9999", o["order"]))

    @staticmethod
    def _done_by(shop: Shop, times: Dict[str, Any], batch: str, day: int) -> float:
        """The share of a batch that has left its last machine when this day ends."""
        job, start = shop.jobs[batch], times[batch][0]
        if not job.centre or not job.minutes or start >= day + 1:
            return 0.0
        return min(1.0, (shop.minute(job.centre, day + 1) - shop.minute(job.centre, start)) / job.minutes)

    def material_wait(self, batch: str, times: Dict[str, Any]) -> str:
        """The bought material that held up a batch or anything it is made from, if one did."""
        by_id = {j.id: j for j in self.jobs}
        key: Optional[str] = batch
        while key:
            if key in self.waits and self.ready[key] >= 1 and times[key][0] < self.ready[key] + 1:
                return str(self.items[self.waits[key]]["name"])
            job = by_id[key]
            key = max(job.after, key=lambda k: times[k][1]) if job.after else None
        return ""

    def _minutes(self, item: str) -> Dict[str, float]:
        """Minutes on each work centre for one good unit, with everything made for it."""
        out: Dict[str, float] = defaultdict(float)
        for part, each in {item: 1.0, **self.usage.get(item, {})}.items():
            rate = 1 - self.losses.get(part, NO_LOSS)["rate"]
            for s in self.items[part]["steps"]:
                if s["work_center_id"] in self.facts["centres"] and not int(s["is_subcontract"] or 0):
                    out[s["work_center_id"]] += each * float(s["run_minutes"]) / rate
        return dict(out)

    def buying(self) -> List[Dict[str, Any]]:
        return [{"id": i, "name": self.items[i]["name"], "uom": self.items[i]["uom"], "qty": round(q, 2)} for i, q in sorted(self.bought.items(), key=lambda p: -p[1] * float(self.items[p[0]]["standard_cost"])) if q > SMALL]
