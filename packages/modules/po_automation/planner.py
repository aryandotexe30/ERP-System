"""Joins the company's records to the scheduling engine and turns its answer into a plan people can check."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from packages.core.utils import round_money, to_decimal
from packages.modules.po_automation import scheduling as engine
from packages.modules.po_automation.workforce import TINY, Crew, Task

ZERO = Decimal("0")
MAX_ROUNDS = 20  # of planning and giving out the work in turn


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


def clock(minutes: Any) -> str:
    """Working time in hours, to the nearest quarter."""
    quarters = int((to_decimal(minutes) / 15).to_integral_value())
    return f"{num(Decimal(quarters) / 4)} h" if quarters else "under 15 min"


def centre_time(raw: Dict[str, Any], wc_id: str) -> Tuple[Callable[[str], Decimal], Callable[[str], Decimal]]:
    """Planned minutes a centre runs on a day, and what other work leaves of them."""
    centre = raw["centres"][wc_id]

    def per_day(day: str) -> Decimal:
        return ZERO if day in raw["holidays"] else centre["by_weekday"][dt.date.fromisoformat(day).isoweekday()]
    return per_day, engine.free_minutes(per_day, centre["load"], raw["today"])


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
    free = {wc_id: centre_time(raw, wc_id)[1] for wc_id in raw["centres"]}
    return engine.Facts(today=today, items=items, needs=raw["materials"], minutes=lambda wc, day: free[wc](day) if wc in free else ZERO,
                        centres={k: c["name"] for k, c in raw["centres"].items()}, is_working=raw["is_working"])


def make_plan(raw: Dict[str, Any], extra_supply: Dict[str, List[Tuple[str, Decimal, str]]], lines: Sequence[Dict[str, Any]], needed_by: str, pack_days: int,
              buying: Dict[str, Dict[str, Any]], crew: Optional[Crew] = None) -> Dict[str, Any]:
    """`lines` hold line_id, item_id, qty (in stock units) and needed_by. `buying` gives supplier and cost by item.

    With a crew, a machine only runs while someone who can run it is free.
    """
    for item in raw["items"].values():
        if item["supply_type"] != "buy" and not item["has_recipe"]:
            return _impossible(f"{item['name']} is set to be made, but it has no active recipe (BOM). Add one under Manufacturing, or mark it as bought")
    facts = to_facts(raw, extra_supply)
    wanted: Dict[str, Decimal] = {}
    for line in lines:
        wanted[line["item_id"]] = wanted.get(line["item_id"], ZERO) + line["qty"]
    try:
        staffed, result, names = _with_people(raw, facts, wanted, crew)
        out = _describe(raw, staffed, result, lines, wanted, needed_by, pack_days, buying)
        out["people"] = _people(out, names, crew)
        out["more_people"] = _more_people(facts, staffed, result, wanted, pack_days, max(ln["ready"] for ln in out["lines"])) if crew else ""
        out["words"] = words_for(out)
    except engine.CannotPlan as exc:
        return _impossible(str(exc))
    out["key"] = hashlib.sha256(json.dumps([out["options"], out["make"], out["buy"], out["outside"], out["lines"], out["people"]["work"]], sort_keys=True).encode()).hexdigest()[:16]
    return out


def _with_people(raw: Dict[str, Any], facts: engine.Facts, wanted: Dict[str, Decimal], crew: Optional[Crew]) -> Tuple[engine.Facts, Dict[str, Any], Dict[str, Any]]:
    """Plan and give out the work in turn, until nobody is needed in two places at once."""
    if not crew or not crew.centres:
        return facts, engine.plan(facts, wanted), {"work": [], "short": []}
    most: Dict[Tuple[str, str], Decimal] = {}

    def minutes(wc: str, day: str) -> Decimal:
        free = facts.minutes(wc, day)
        if wc in crew.centres:
            free = min(free, crew.minutes(wc, day))
        return min(free, most[wc, day]) if (wc, day) in most else free
    staffed = facts._replace(minutes=minutes)
    for _ in range(MAX_ROUNDS):
        result = engine.plan(staffed, wanted)
        tasks = [Task((item_id, n), s["step"].centre, tuple(s["days"])) for item_id, time in result["times"].items() for n, s in enumerate(time["steps"]) if s["step"].centre]
        names = crew.assign(tasks)
        if not names["short"]:
            break
        for _key, wc, day, lacks in names["short"]:  # the machine can't run that long that day, so the next round starts from less
            centre = crew.centres[wc]
            used = sum((m for t in tasks if t.centre == wc for d, m in t.days if d == day), ZERO)
            most[wc, day] = max(ZERO, min(most.get((wc, day), used), used) - lacks / centre.crew * centre.efficiency)
    return staffed, result, names


def _people(out: Dict[str, Any], names: Dict[str, Any], crew: Optional[Crew]) -> Dict[str, Any]:
    """Who does what, and how much time each person who could do this work has."""
    steps = {(m["item_id"], n): (m, s) for m in out["make"] for n, s in enumerate(m["steps"])}
    wanted = {s["centre_id"]: s["centre"] for _, s in steps.values() if s.get("centre_id")}
    found: Dict[str, Any] = {"asked": crew is not None, "work": [], "rows": [], "short": [], "nobody_listed": sorted(name for wc, name in wanted.items() if not crew or wc not in crew.centres)}
    if not crew:
        return found
    for key, (job, step) in steps.items():
        days = [{"day": d, "person": p, "minutes": float(round_money(m))} for k, d, p, m in names["work"] if k == key]
        who = [{"id": p, "name": crew.people[p].name, "minutes": sum(d["minutes"] for d in days if d["person"] == p)} for p in dict.fromkeys(d["person"] for d in days)]
        if step.get("centre_id") in crew.centres:
            found["work"].append({"item_id": key[0], "step": key[1], "name": step["name"], "centre": step["centre"], "for": job["name"], "qty": job["qty"], "uom": job["uom"], "start": step["start"], "end": step["end"], "who": who, "days": days})
    for key, _wc, day, minutes in names["short"]:
        job, step = steps[key]
        found["short"].append(f"{step['name']} of {job['name']} needs {clock(minutes)} more of someone's time on {long_date(day)}")
    listed = [p for p in crew.people if any(p in crew.centres[wc].people for wc in wanted if wc in crew.centres)]
    if not listed:
        return found
    window = sorted({d["day"] for w in found["work"] for d in w["days"]} | {day for _, _, day, _ in names["short"]})  # only the days this order's work runs
    found.update({"from": window[0], "to": window[-1], "days": len(window)})
    for p in sorted(listed, key=lambda p: crew.people[p].name):
        shift = sum((crew.at_work(p, d) for d in window), ZERO)
        other = sum((crew.other(p, d) for d in window), ZERO)
        given = [g for g in crew.given if g.person == p and g.day in window]
        named = sum((g.minutes for g in given), ZERO)
        here = sum((m for _, _, q, m in names["work"] if q == p), ZERO)
        left = max(ZERO, shift - named - other - here)
        how = f"{clock(shift)} at work" if shift else "Not at work on these days"
        out_on = [d for d in window if not crew.at_work(p, d) and any(c.machine_day(d) > 0 for c in crew.centres.values() if p in c.people)]
        how += f", not in on {join([long_date(d) for d in out_on[:4]])}{' and later' if len(out_on) > 4 else ''}" if out_on and shift else ""
        how += f", less {clock(named)} on {join(sorted({g.what for g in given}))}" if named > TINY else ""
        how += f", less {clock(other)} as their share of other work on these machines" if other > TINY else ""
        found["rows"].append({"id": p, "name": crew.people[p].name, "job": crew.people[p].job, "runs": [c.name for c in crew.centres.values() if p in c.people], "shift": float(shift), "named": float(named),
                              "busy_with": sorted({g.what for g in given}), "other": float(other), "here": float(here), "left": float(left), "how": how})
    return found


def _more_people(facts: engine.Facts, staffed: engine.Facts, result: Dict[str, Any], wanted: Dict[str, Decimal], pack_days: int, last: str) -> str:
    """Whether the date waits for people and not for machines, worked out by planning again as if enough of them were there."""
    again = engine.plan(facts, wanted)
    sooner = _send_day(facts, again["ready"], pack_days)
    if sooner >= last:
        return ""
    used = {s["step"].centre for t in result["times"].values() for s in t["steps"] if s["step"].centre}
    days = [engine.after(facts.today, n) for n in range(1, (dt.date.fromisoformat(last) - dt.date.fromisoformat(facts.today)).days)]
    tight = sorted(facts.centres[wc] for wc in used if any(staffed.minutes(wc, d) < facts.minutes(wc, d) for d in days))
    return f"With more people on {join(tight)}, everything could go on {long_date(sooner)} instead of {long_date(last)}" if tight else ""


def _impossible(reason: str) -> Dict[str, Any]:
    return {"possible": False, "reason": reason, "options": [], "make": [], "buy": [], "outside": [], "lines": [], "stock": [], "people": {}, "more_people": "", "words": [reason], "key": ""}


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
    return out


def _option(key: str, label: str, parts: List[Tuple[str, str]], fits: bool) -> Dict[str, Any]:
    return {"id": key, "label": label, "parts": [{"day": d, "what": w} for d, w in parts], "last": parts[-1][0], "on_time": fits}


def _step(raw: Dict[str, Any], placed: Dict[str, Any], qty: Decimal) -> Dict[str, Any]:
    step: engine.Step = placed["step"]
    base = {"name": step.name, "checked": step.checked, "start": placed["start"], "end": placed["end"]}
    if not step.centre:
        return {**base, "centre": "Outside", "minutes": None, "how": "Done outside, for the item's usual days"}
    centre = raw["centres"][step.centre]
    return {**base, "centre_id": step.centre, "centre": centre["name"], "minutes": float(placed["minutes"]),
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


def buy_groups(wanted: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One purchase order per supplier and arrival day. What nobody has supplied yet is the group without a supplier."""
    groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for need in wanted:
        known = need.get("vendor_id") and need.get("unit_cost")
        key = (need["vendor_id"], need["arrives"]) if known else ("", "")
        groups.setdefault(key, {"vendor_id": key[0], "vendor": need.get("vendor", "") if known else "", "arrives": key[1], "needs": []})["needs"].append(need)
    return list(groups.values())


def words_for(plan: Dict[str, Any]) -> List[str]:
    """The plan in plain sentences. Every figure comes from the plan itself."""
    out = []
    ready = [ln for ln in plan["lines"] if not ln["later"]]
    if len(ready) == len(plan["lines"]):
        out.append("Everything on this order is in the store, so it can go straight out.")
    if plan["make"]:
        out.append("Make " + join([f"{num(m['qty'])} {m['uom']} of {m['name']}" for m in plan["make"]]) + ".")
        names = list(dict.fromkeys(w["name"] for work in (plan.get("people") or {}).get("work", []) for w in work["who"]))
        if names:
            out.append(f"{join(names)} {'is' if len(names) == 1 else 'are'} free to do it.")
    if plan["outside"]:
        out.append("Send out " + join([f"{num(m['qty'])} {m['uom']} of {m['name']}" for m in plan["outside"]]) + " for job work.")
    if plan["buy"]:
        out.append("Buy " + join([f"{num(b['qty'])} {b['uom']} of {b['name']}" for b in plan["buy"]]) + ".")
    chosen = next(o for o in plan["options"] if o["id"] == plan["choice"])
    if len(chosen["parts"]) > 1:
        out.append(f"What is in the store can go on {long_date(chosen['parts'][0]['day'])} and the rest on {long_date(chosen['last'])}.")
    else:
        out.append(f"Everything can go on {long_date(chosen['last'])}.")
    if plan["held_up"]:
        out.append(f"What sets this date: {join(plan['held_up'])}.")
    if plan["needed_by"] and not chosen["on_time"]:
        out.append(f"The customer asked for {long_date(plan['needed_by'])}, so this is late.")
        out += [hint + "." for hint in (plan["faster"], plan.get("more_people")) if hint]
    return out


def join(parts: Sequence[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
