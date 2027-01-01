"""Writes what each team, worker, supplier and customer has to know about an approved order, each with only their own part.

Every figure, name and date comes from the plan and the records made from it. Nothing here sends anything.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, NamedTuple, Sequence, Tuple

from packages.modules.po_automation.planner import buy_groups, clock, join, long_date, num

MOST_LINES = 12


class Team(NamedTuple):
    label: str
    about: str
    permissions: Tuple[str, ...]   # who is told until an administrator chooses the people
    departments: Tuple[str, ...]   # or, better, whoever is in a department with this name
    outside: bool = False          # goes to someone who is not staff


TEAMS: Dict[str, Team] = {
    "production": Team("Production", "What to make, where and when", ("manufacturing.write",), ("production", "manufacturing", "factory")),
    "stores": Team("Stores", "What to give out, what is coming, what to pack", ("inventory.write",), ("stores", "store", "warehouse")),
    "purchase": Team("Purchase", "What to buy and by when", ("procurement.write",), ("purchase", "procurement", "buying")),
    "people": Team("Workforce", "Who works on what and when", ("hrms.write", "manufacturing.write"), ("hr", "human resources", "personnel")),
    "quality": Team("Quality", "Which steps need a check", ("qms.inspect",), ("quality",)),
    "accounts": Team("Accounts", "What the order is worth and what has to be paid", ("finance.write",), ("accounts", "finance")),
    "sales": Team("Sales", "What to tell the customer", ("sales.write",), ("sales",)),
    "worker": Team("Each worker", "Their own work and days", (), ()),
    "supplier": Team("Suppliers", "What you order from each of them", (), (), True),
    "customer": Team("The customer", "That the order is taken, and when it comes", (), (), True),
}


def _list(rows: Sequence[str]) -> List[str]:
    return [f"- {r}" for r in rows[:MOST_LINES]] + ([f"- and {len(rows) - MOST_LINES} more, in the app"] if len(rows) > MOST_LINES else [])


def _amount(need: Dict[str, Any]) -> str:
    return f"{num(need['qty'])} {need['uom']} of {need['name']}"


def _days(first: str, last: str) -> str:
    return long_date(first) if first == last else f"{long_date(first)} to {long_date(last)}"


def compose(order: Dict[str, Any], plan: Dict[str, Any], company: str, numbers: Dict[str, List[str]], money: Any, held: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """One message for each team that has a part in this order: team, subject, body, and for some of them the one it is for.

    `numbers` holds the numbers of the records made, by kind, in the order the plan lists them. It is empty before the approval.
    """
    option = next(o for o in plan["options"] if o["id"] == plan["choice"])
    split, last = len(option["parts"]) > 1, option["last"]
    name = f"PO {order['po_number']} from {order['customer']}"
    goes = f"What is in the store goes on {long_date(option['parts'][0]['day'])}, the rest on {long_date(last)}" if split else f"Everything goes on {long_date(last)}"
    asked = f" They asked for {long_date(plan['needed_by'])}." if plan["needed_by"] else ""
    out: List[Dict[str, Any]] = []

    def add(team: str, subject: str, body: List[str], **more: Any) -> None:
        out.append({"team": team, "subject": subject, "body": "\n".join(body).strip(), **more})

    def number(kind: str, n: int) -> str:
        found = numbers.get(kind, [])
        return f"{found[n]}: " if n < len(found) else ""

    work = (plan.get("people") or {}).get("work", [])

    def who(item_id: str, step: int) -> str:
        found = next((w for w in work if (w["item_id"], w["step"]) == (item_id, step)), None)
        return f", {join([x['name'] for x in found['who']])}" if found and found["who"] else ""

    if plan["make"] or plan["outside"]:
        body = [f"{name} is approved. {goes}.", ""]
        if plan["make"]:
            body.append("To make:")
            for n, job in enumerate(plan["make"][:MOST_LINES]):
                body.append(f"- {number('work_order', n)}{_amount(job)}, {_days(job['start'], job['finish'])}")
                body += [f"   {s['name']} at {s['centre']}, {_days(s['start'], s['end'])}{who(job['item_id'], k)}" for k, s in enumerate(job["steps"])]
            if len(plan["make"]) > MOST_LINES:
                body.append(f"- and {len(plan['make']) - MOST_LINES} more, in the app")
        if plan["outside"]:
            body += ["To send out for job work:", *_list([f"{number('subcontract_order', n)}{_amount(j)} to {j.get('vendor') or 'the job worker'}, back by {long_date(j['finish'])}" for n, j in enumerate(plan["outside"])])]
        add("production", f"To make for {name}", body)

    give = [s for s in plan["stock"] if s["level"] > 0 and s["from_stock"] > 0]
    groups = buy_groups(plan["buy"])
    coming = [f"{_amount(b)}{' from ' + g['vendor'] if g['vendor'] else ''}, {long_date(b['arrives'])}" for g in groups for b in g["needs"]]
    pack = [f"{num(ln['qty'])} {ln['uom']} of {ln['name']}" for ln in order["lines"]]
    add("stores", f"Stock for {name}", [
        f"{name} is approved.", "", *(["Keep ready for production:", *_list([f"{num(math.ceil(s['from_stock'] * 100 - 0.0001) / 100)} {s['uom']} of {s['name']}" for s in give]), ""] if give else []),
        *(["Goods to expect:", *_list(coming), ""] if coming else []), "To pack:", *_list(pack), f"{goes}."])

    if groups:
        ordered = [g for g in groups if g["vendor_id"]]
        unknown = [b for g in groups if not g["vendor_id"] for b in g["needs"]]
        body = [f"{name} needs materials we don't have.", ""]
        if ordered:
            body.append("Ordered:" if numbers.get("purchase_order") else "To order:")
            body += _list([f"{number('purchase_order', n)}{join([_amount(b) for b in g['needs']])} from {g['vendor']}, needed here by {long_date(g['arrives'])}" + (". Waits for approval" if n < len(numbers.get("purchase_order", [])) and numbers["purchase_order"][n] in held else "") for n, g in enumerate(ordered)])
        if unknown:
            body += ["No supplier yet. Please find one:", *_list([_amount(b) for b in unknown])]
        if plan["faster"]:
            body += ["", f"{plan['faster']}."]
        add("purchase", f"To buy for {name}", body)

    if work:
        days: Dict[str, List[str]] = {}
        for w in work:
            for x in w["who"]:
                own = [d["day"] for d in w["days"] if d["person"] == x["id"]]
                days.setdefault(x["name"], []).append(f"{w['name']}, {num(w['qty'])} {w['uom']} of {w['for']}, {_days(own[0], own[-1])}, {clock(x['minutes'])}")
        rows = plan["people"]["rows"]
        body = [f"People needed for {name}:", ""]
        for person, jobs in days.items():
            body += [person, *_list(jobs)]
        away = [r["name"] for r in rows if not r["shift"]]
        spare = [r["name"] for r in rows if r["shift"] and not r["here"] and r["left"] >= 60]
        body += [""] + ([f"Free if someone falls out: {join(spare)}."] if spare else []) + ([f"Away on those days: {join(away)}."] if away else [])
        body += [f"{t}." for t in plan["people"]["short"]] + ([f"{plan['more_people']}."] if plan.get("more_people") else [])
        if plan["people"]["nobody_listed"]:
            body.append(f"Nobody is listed yet for {join(plan['people']['nobody_listed'])}.")
        add("people", f"Who works on {name}", body)
        for p in dict.fromkeys(x["id"] for w in work for x in w["who"]):
            own_rows, person = [], ""
            for w in work:
                for x in w["who"]:
                    if x["id"] == p:
                        own, person = [d["day"] for d in w["days"] if d["person"] == p], x["name"]
                        n = next(i for i, j in enumerate(plan["make"]) if j["item_id"] == w["item_id"])
                        own_rows.append((own[0], f"{_days(own[0], own[-1])}: {w['name']} at {w['centre']}, {number('work_order', n)}{num(w['qty'])} {w['uom']} of {w['for']}, about {clock(x['minutes'])}"))
            add("worker", f"Your work for {order['customer']}", [f"Hello {person.split()[0]},", "", "You have new work:", *_list([r for _, r in sorted(own_rows)])], employee_id=p, to=person)

    checks = [f"{s['name']} on {_amount(m)}, after {long_date(s['end'])}" for m in plan["make"] for s in m["steps"] if s["checked"]]
    if checks:
        add("quality", f"Checks for {name}", ["These steps wait for a quality check before the work can go on:", "", *_list(checks)])

    spend = sum(float(b.get("unit_cost") or 0) * b["qty"] for b in [*plan["buy"], *plan["outside"]])
    add("accounts", f"{name} is taken", [f"{name} is worth {money(order['value'])} with GST, sales order {numbers['sales_order'][0]}." if numbers.get("sales_order") else f"{name} is worth {money(order['value'])} with GST.",
                                         f"{goes}, so the invoice follows then.", *([f"Purchases and job work for it come to about {money(spend)} before GST."] if spend else [])])
    add("sales", f"{name}: what to tell them", [f"{name} is approved" + (f" as {numbers['sales_order'][0]}" if numbers.get("sales_order") else "") + f". {goes}.{asked}", *(["", f"This is late because: {join(plan['held_up'])}."] if plan["needed_by"] and not option["on_time"] and plan["held_up"] else [])])

    for n, g in enumerate(g for g in groups if g["vendor_id"]):
        made = numbers["purchase_order"][n] if numbers.get("purchase_order") else ""
        out.append(supplier_message(g, company, made, made in held, money))
    add("customer", f"Your order {order['po_number']}", [
        f"Dear {order['customer']},", "", f"Thank you for your purchase order {order['po_number']}{' of ' + long_date(order['po_date']) if order['po_date'] else ''}. We have taken it" + (f" as our order {numbers['sales_order'][0]}" if numbers.get("sales_order") else "") + ":",
        *_list(pack), "", f"We plan to send {'what is ready on ' + long_date(option['parts'][0]['day']) + ' and the rest' if split else 'everything'} on {long_date(last)}.", "", company], to=order["customer"])
    return out


def supplier_message(group: Dict[str, Any], company: str, number: str, held: bool, money: Any) -> Dict[str, Any]:
    return {"team": "supplier", "subject": f"Purchase order {number} from {company}" if number else f"Purchase order from {company}", "vendor_id": group["vendor_id"], "to": group["vendor"], "po_no": number, "held": held, "body": "\n".join([
        f"Dear {group['vendor']},", "", "Please supply:", *_list([f"{_amount(b)} at {money(b['unit_cost'])} a {b['uom']} before GST" for b in group["needs"]]), "", f"We need it at our works by {long_date(group['arrives'])}. Please confirm the date.", "", company])}


def handed_over(work: Dict[str, Any], old: str, new: str, names: Dict[str, str]) -> List[Dict[str, Any]]:
    what, when = f"{work['step']} of {work['item']}, {work['wo_no']}", _days(work["from"], work["to"])
    return [
        {"team": "worker", "employee_id": new, "to": names[new], "subject": f"New work for you: {work['step']}", "body": f"Hello {names[new].split()[0]},\n\nYou take over from {names[old]}:\n- {when}: {what}, about {clock(work['minutes'])}"},
        {"team": "worker", "employee_id": old, "to": names[old], "subject": f"{names[new]} takes over {work['step']}", "body": f"Hello {names[old].split()[0]},\n\n{names[new]} now does this, so you don't have to:\n- {when}: {what}"},
    ]


def taken_back(subject: str, po_number: str, outside: bool, to: str, company: str) -> Tuple[str, str]:
    """What to say to someone who was told of an order that is now undone."""
    if outside:
        return f"Cancelled: {subject}", f"Dear {to},\n\nPlease disregard our message \"{subject}\". It no longer applies. We are sorry for the trouble.\n\n{company}"
    return f"Cancelled: PO {po_number}", f"PO {po_number} was undone, and everything set up for it is cancelled. Please stop any work on it."
