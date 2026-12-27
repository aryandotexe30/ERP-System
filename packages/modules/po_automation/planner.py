"""Joins the company's records to the scheduling engine and turns its answer into a plan people can check."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

from packages.core.utils import round_money, to_decimal
from packages.modules.po_automation import scheduling as engine

ZERO = Decimal("0")
MAKES = {"make": "make", "buy": "buy", "subcontract": "subcontract"}


def long_date(day: str) -> str:
    date = dt.date.fromisoformat(day[:10])
    return f"{date.day} {date:%b %Y}"


def num(value: Any) -> str:
    text = f"{to_decimal(value):.4f}".rstrip("0").rstrip(".")
    whole, _, rest = text.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while head:
            parts.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([*parts, tail])
    return f"{whole}.{rest}" if rest else whole


def hours(minutes: Decimal) -> str:
    whole = engine.round_up(minutes)
    return f"{whole} min" if whole < 60 else f"{whole // 60} h {whole % 60} min" if whole % 60 else f"{whole // 60} h"


def to_facts(raw: Dict[str, Any], extra_supply: Dict[str, List[Tuple[str, Decimal, str]]]) -> engine.Facts:
    today = raw["today"]
    tomorrow = engine.after(today, 1)
    items = {}
    for item_id, i in raw["items"].items():
        # Goods that should have come already are not in the store, so they are counted from tomorrow.
        supply = [(max(day, tomorrow), qty, ref) for day, qty, ref in [*i["supply"], *extra_supply.get(item_id, [])]]
        items[item_id] = engine.Item(
            id=item_id, name=i["name"], uom=i["uom"], source=i["supply_type"], lead_days=i["lead_time_days"], on_hand=i["on_hand"], free=i["available"],
            demand=tuple(i["demand"]), supply=tuple(sorted(supply)), lot=i["lot"],
            steps=tuple(engine.Step(s["name"], None if s["is_subcontract"] else s["work_center_id"], to_decimal(s["setup_minutes"]), to_decimal(s["run_minutes"]), bool(s["qc_required"])) for s in i["steps"]),
        )
    free = {}
    for wc_id, centre in raw["centres"].items():
        def per_day(day: str, hours_: Dict[int, Decimal] = centre["by_weekday"]) -> Decimal:
            return ZERO if day in raw["holidays"] else hours_[dt.date.fromisoformat(day).isoweekday()]
        free[wc_id] = engine.free_minutes(per_day, centre["load"], today)
    return engine.Facts(today=today, items=items, needs=raw["materials"], minutes=lambda wc, day: free[wc](day) if wc in free else ZERO,
                        centres={k: c["name"] for k, c in raw["centres"].items()}, is_working=raw["is_working"])


def make_plan(raw: Dict[str, Any], extra_supply: Dict[str, List[Tuple[str, Decimal, str]]], lines: Sequence[Dict[str, Any]], needed_by: str, pack_days: int,
              buying: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """`lines` hold line_id, item_id, qty (in stock units) and needed_by. `buying` gives supplier and cost by item."""
    for item in raw["items"].values():
        if item["supply_type"] != "buy" and not item["has_recipe"]:
            return _impossible(f"{item['name']} is set to be made, but it has no active recipe (BOM). Add one under Manufacturing, or mark it as bought")
    facts = to_facts(raw, extra_supply)
    wanted: Dict[str, Decimal] = {}
    for line in lines:
        wanted[line["item_id"]] = wanted.get(line["item_id"], ZERO) + line["qty"]
    try:
        result = engine.plan(facts, wanted)
        out = _describe(raw, facts, result, lines, wanted, needed_by, pack_days, buying)
    except engine.CannotPlan as exc:
        return _impossible(str(exc))
    out["key"] = hashlib.sha256(json.dumps([out["options"], out["make"], out["buy"], out["outside"], out["lines"]], sort_keys=True).encode()).hexdigest()[:16]
    return out


def _impossible(reason: str) -> Dict[str, Any]:
    return {"possible": False, "reason": reason, "options": [], "make": [], "buy": [], "outside": [], "lines": [], "stock": [], "words": [reason], "key": ""}


def _send_day(facts: engine.Facts, ready: engine.Moment, pack_days: int) -> str:
    return engine.next_working(facts, engine.after(max(ready.day, facts.today), pack_days))


def _describe(raw: Dict[str, Any], facts: engine.Facts, result: Dict[str, Any], lines: Sequence[Dict[str, Any]], wanted: Dict[str, Decimal], needed_by: str,
              pack_days: int, buying: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    netted, times = result["net"], result["times"]
    out: Dict[str, Any] = {"possible": True, "reason": "", "today": facts.today, "make": [], "buy": [], "outside": [], "stock": [], "lines": []}
    for item_id, row in netted.items():
        item: engine.Item = row["item"]
        time = times[item_id]
        base = {"item_id": item_id, "name": item.name, "sku": raw["items"][item_id]["sku"], "uom": item.uom}
        promised = sum((q for _, q, _ in item.demand), ZERO)
        how = f"{num(row['need'])} needed. {num(item.on_hand)} in the store"
        how += f", {num(promised)} wanted by other orders" if promised else ""
        how += f", so {num(row['free'])} free" if row["free"] != item.on_hand else ""
        how += "".join(f". {num(q)} free from goods due {long_date(d)}" for d, q in row["coming"])
        if row["order"] > 0:
            how += f". Short by {num(row['short'])}" + (f", made up to {num(row['order'])} by the lot rule" if row["order"] != row["short"] else "")
        out["stock"].append({**base, "level": row["level"], "need": float(row["need"]), "in_store": float(item.on_hand), "from_stock": float(row["stock"]), "coming": float(sum((q for _, q in row["coming"]), ZERO)),
                             "short": float(row["short"]), "how": how})
        if row["order"] <= 0:
            continue
        if item.source == "buy":
            out["buy"].append({**base, "qty": float(row["order"]), "arrives": time["arrives"], "lead_days": item.lead_days, "how": f"{item.lead_days} days to come after ordering today", **buying.get(item_id, {})})
            continue
        waits = facts.items[time["waits_for"]].name if time["waits_for"] else ""
        entry = {**base, "level": row["level"], "qty": float(row["order"]), "extra": float(row["order"] - row["short"]), "start": time["start"].day, "finish": time["finish"].day, "waits_for": waits,
                 "steps": [_step(raw, s, row["order"]) for s in time["steps"]]}
        if item.source == "subcontract":
            out["outside"].append({**entry, **buying.get(item_id, {}), "how": f"{item.lead_days} days with the job worker once the materials are there"})
        else:
            entry["how"] = f"No step has a work centre, so its usual {item.lead_days} days are used" if "by_lead_time" in time else ""
            out["make"].append(entry)
    out["make"].sort(key=lambda m: (-m["level"], m["name"]))

    left = {i: netted[i]["stock"] for i in wanted}
    today_send = _send_day(facts, engine.Moment(facts.today), pack_days)
    for line in lines:
        now = min(left[line["item_id"]], line["qty"])
        left[line["item_id"]] -= now
        later = line["qty"] - now
        ready = result["ready_by_item"][line["item_id"]] if later else engine.Moment(facts.today)
        out["lines"].append({"line_id": line["line_id"], "item_id": line["item_id"], "qty": float(line["qty"]), "now": float(now), "later": float(later), "ready": _send_day(facts, ready, pack_days), "needed_by": line["needed_by"] or needed_by})
    last = max(ln["ready"] for ln in out["lines"])
    out["options"] = [_option("together", "Send everything together", [(last, "Everything")], all(last <= ln["needed_by"] for ln in out["lines"] if ln["needed_by"]))]
    if last > today_send and any(ln["now"] > 0 for ln in out["lines"]):
        # What is in the store goes first, so only what comes later can miss its date.
        fits = all((ln["ready"] if ln["later"] else today_send) <= ln["needed_by"] for ln in out["lines"] if ln["needed_by"])
        out["options"].append(_option("split", "Send what is in stock now, the rest later", [(today_send, "What is in the store"), (last, "The rest")], fits))
    dated = [ln["needed_by"] for ln in out["lines"] if ln["needed_by"]]
    out["needed_by"] = min(dated) if dated else ""
    out["choice"] = "together" if out["options"][0]["on_time"] or len(out["options"]) == 1 else "split"
    out["held_up"] = _held_up(facts, result)
    out["faster"] = _faster(facts, result, wanted, pack_days, last)
    out["checked_steps"] = [f"{s['name']} on {m['name']}" for m in out["make"] for s in m["steps"] if s["checked"]]
    out["cost"] = float(round_money(sum((qty * to_decimal(raw["items"][i]["standard_cost"]) for i, qty in wanted.items()), ZERO)))
    out["words"] = words_for(out)
    return out


def _option(key: str, label: str, parts: List[Tuple[str, str]], fits: bool) -> Dict[str, Any]:
    return {"id": key, "label": label, "parts": [{"day": d, "what": w} for d, w in parts], "last": parts[-1][0], "on_time": fits}


def _step(raw: Dict[str, Any], placed: Dict[str, Any], qty: Decimal) -> Dict[str, Any]:
    step: engine.Step = placed["step"]
    base = {"name": step.name, "checked": step.checked, "start": placed["start"], "end": placed["end"]}
    if not step.centre:
        return {**base, "centre": "Outside", "minutes": None, "how": "Done outside, for the item's usual days"}
    centre = raw["centres"][step.centre]
    return {**base, "centre": centre["name"], "minutes": float(placed["minutes"]),
            "how": f"{num(step.setup)} min to set up + {num(step.run)} min × {num(qty)} = {hours(placed['minutes'])}. {centre['name']} has {centre['units']} working at {num(centre['efficiency_pct'])}%"}


def _held_up(facts: engine.Facts, result: Dict[str, Any]) -> List[str]:
    out = []
    for item_id in engine.held_up_by(result):
        item, row, time = facts.items[item_id], result["net"][item_id], result["times"][item_id]
        if row["order"] <= 0:
            if row["coming"]:
                out.append(f"{item.name} is on the way and due {long_date(row['coming'][-1][0])}")
        elif item.source == "buy":
            out.append(f"{item.name} takes {item.lead_days} days to come, so it is here on {long_date(time['arrives'])}")
        else:
            out.append(f"{item.name} is made from {long_date(time['start'].day)} to {long_date(time['finish'].day)}")
    return out


def _faster(facts: engine.Facts, result: Dict[str, Any], wanted: Dict[str, Decimal], pack_days: int, last: str) -> str:
    """What would bring the date forward, worked out by planning again with that one material already here."""
    bought = [i for i in engine.held_up_by(result) if result["net"][i]["order"] > 0 and facts.items[i].source == "buy"]
    if not bought:
        return ""
    item = facts.items[bought[-1]]
    here = {**facts.items, item.id: item._replace(lead_days=0)}
    again = engine.plan(facts._replace(items=here), wanted)
    sooner = _send_day(facts, again["ready"], pack_days)
    return f"If {item.name} came today, everything could go on {long_date(sooner)} instead of {long_date(last)}" if sooner < last else ""


def words_for(plan: Dict[str, Any]) -> List[str]:
    """The plan in plain sentences. Every figure comes from the plan itself."""
    out = []
    ready = [ln for ln in plan["lines"] if not ln["later"]]
    if len(ready) == len(plan["lines"]):
        out.append("Everything on this order is in the store, so it can go straight out.")
    if plan["make"]:
        out.append("Make " + _join([f"{num(m['qty'])} {m['uom']} of {m['name']}" for m in plan["make"]]) + ".")
    if plan["outside"]:
        out.append("Send out " + _join([f"{num(m['qty'])} {m['uom']} of {m['name']}" for m in plan["outside"]]) + " for job work.")
    if plan["buy"]:
        out.append("Buy " + _join([f"{num(b['qty'])} {b['uom']} of {b['name']}" for b in plan["buy"]]) + ".")
    chosen = next(o for o in plan["options"] if o["id"] == plan["choice"])
    if len(chosen["parts"]) > 1:
        out.append(f"What is in the store can go on {long_date(chosen['parts'][0]['day'])} and the rest on {long_date(chosen['last'])}.")
    else:
        out.append(f"Everything can go on {long_date(chosen['last'])}.")
    if plan["held_up"]:
        out.append(f"What sets this date: {_join(plan['held_up'])}.")
    if plan["needed_by"] and not chosen["on_time"]:
        out.append(f"The customer asked for {long_date(plan['needed_by'])}, so this is late.")
        if plan["faster"]:
            out.append(plan["faster"] + ".")
    return out


def _join(parts: Sequence[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
