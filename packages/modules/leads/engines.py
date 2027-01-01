"""The sums behind leads: how promising one is, what to do next, and what won and lost leads teach. No database and no AI here."""
from __future__ import annotations

import datetime as dt
import math
import re
from statistics import median
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

MIN_CLOSED = 10  # fewer closed leads than this say nothing about how often you win
SOURCES = {
    "referral": "Someone referred them", "customer": "Already your customer", "manual": "Walked in or called", "web": "Your website", "email": "Email",
    "portal": "Enquiry portal", "campaign": "Advert or fair", "found": "You found them",
}
ASKED = {"referral": 30, "customer": 30, "manual": 30, "web": 25, "email": 25, "portal": 20, "campaign": 15, "found": 5}
TRIES = (1, 3, 7)  # days to wait after the first, second and third try without an answer


def days_between(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b[:10]) - dt.date.fromisoformat(a[:10])).days


def after(day: str, days: int) -> str:
    return (dt.date.fromisoformat(day[:10]) + dt.timedelta(days=days)).isoformat()


def talks(contacts: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted((c for c in contacts if c["kind"] != "note"), key=lambda c: (c["happened_on"], c["created_at"]))


# ── How promising is it? ──────────────────────────────────────────────────
def score(lead: Dict[str, Any], today: str) -> Dict[str, Any]:
    """Out of 100, as a sum that can be shown. It sorts the list; it is not a chance of winning."""
    talk = talks(lead["contacts"])
    last = next((c["outcome"] for c in reversed(talk) if c["outcome"] != "no_answer"), "")
    left = days_between(today, lead["needed_by"]) if lead["needed_by"] else None
    product = bool(lead["item_id"])
    rows = [
        ("Who came to whom", ASKED.get(lead["source"], 15), 30, SOURCES.get(lead["source"], lead["source"])),
        ("What they need", 20 if product else 10 if lead["need"] or lead["product_name"] else 0, 20, "One of your products" if product else "Described, no product chosen" if lead["need"] or lead["product_name"] else "Not known"),
        ("How much", 10 if float(lead["qty"] or 0) > 0 else 5 if float(lead["value"] or 0) > 0 else 0, 10, "Quantity known" if float(lead["qty"] or 0) > 0 else "Only a value" if float(lead["value"] or 0) > 0 else "Not known"),
        ("When", 0 if left is None else 3 if left < 0 else 15 if left <= 60 else 8, 15, "No date" if left is None else "The date has passed" if left < 0 else f"In {left} days"),
        ("Can you reach them", (10 if lead["phone"] else 0) + (5 if lead["email"] else 0), 15, " and ".join(w for w, v in (("phone", lead["phone"]), ("email", lead["email"])) if v).capitalize() or "No phone or email"),
        ("What they said", {"interested": 10, "reached": 6, "not_now": 2}.get(last, 0), 10, {"interested": "Interested", "reached": "You spoke", "not_now": "Not now"}.get(last, "No answer yet" if talk else "Not asked yet")),
    ]
    total = sum(r[1] for r in rows)
    return {"score": total, "level": "hot" if total >= 65 else "warm" if total >= 40 else "cold", "parts": [{"label": a, "points": b, "of": c, "why": d} for a, b, c, d in rows]}


# ── What to do next ───────────────────────────────────────────────────────
REASONS: Tuple[Tuple[str, str, str, str, str], ...] = (
    # key, name, words in what people type, the step where it can be prevented, what to do about it
    ("price", "Price", r"price|pric|cost|expens|cheap|rate|budget|mehen?ga", "quote", "Quote two quantities with two prices, and say what the cheaper offer leaves out. Know your own cost before you go lower."),
    ("delivery", "Delivery too late", r"deliver|late|slow|lead ?time|delay|dispatch", "quote", "Give a date you can keep, and offer part of the quantity earlier."),
    ("sample", "Sample or quality", r"sample|trial|quality|spec|fail|reject|test", "sample", "Ask for the exact conditions of use first, and go along when they try it."),
    ("answer", "They stopped answering", r"answer|respon|reply|contact|silent|unreach", "follow", "Agree on the next date in every call, and try four times on different days before you stop."),
    ("terms", "Payment terms", r"credit|payment|advance|terms", "quote", "Ask about payment days before you quote, and offer a small discount for paying early."),
    ("minimum", "Order too small", r"minimum|moq|small|quantity", "need", "Ask for the quantity in the first call, and have a price for small lots."),
    ("other", "Bought from someone else", r"competit|other supplier|someone else|elsewhere|existing supplier|another", "need", "Ask who supplies them today and what they would change about it."),
    ("timing", "Not needed now", r"not need|no need|postpon|cancel|later|not now|dropped", "need", "Ask when they will need it, and write that date down as the next call."),
)


def reason_key(words: str) -> str:
    return next((key for key, _, pattern, _, _ in REASONS if re.search(pattern, words or "", re.IGNORECASE)), "unsaid" if not (words or "").strip() else words.strip().lower())


def reason_name(key: str, words: str = "") -> str:
    return next((name for k, name, *_ in REASONS if k == key), "No reason written down" if key == "unsaid" else words.strip()[:1].upper() + words.strip()[1:])


def plan(lead: Dict[str, Any], today: str, lost: Dict[str, int], lost_total: int) -> List[Dict[str, Any]]:
    """The way from here to the purchase order. What the records already show is done; the first step after that is next, with its date."""
    talk, deal, source = talks(lead["contacts"]), lead["deal"], lead["source"]
    reached = [c for c in talk if c["outcome"] != "no_answer"]
    trials, quotes = (deal["trials"], deal["quotes"]) if deal else ([], [])
    answered = [t for t in trials if t["result"] != "waiting"]
    quoted = max((q["created_at"][:10] for q in quotes), default="")
    asked = [c for c in reached if quoted and c["happened_on"] > quoted]
    known = bool(lead["item_id"] or lead["product_name"] or lead["need"]) and float(lead["qty"] or 0) > 0
    old = source == "customer"
    tried = 0
    for c in reversed(talk):
        if c["outcome"] != "no_answer":
            break
        tried += 1

    steps: List[Dict[str, Any]] = []

    def step(key: str, title: str, how: str, gap: int, done: str = "", due: str = "") -> None:
        steps.append({"key": key, "title": title, "how": [how], "gap": gap, "done_on": done, "fixed": due})

    if source in ("found", "campaign", "portal"):
        step("check", "Check who they are", "Open their website or GST record. Make sure the business is real, buys what you sell, and find out who decides on buying.", 1)
    if old:
        step("check", "Look at what they bought before", "Read their last orders, and any complaint, late delivery or unpaid bill, before you call.", 1)
    step("contact", "Talk to them", {
        "found": "They don't know you yet. Say in one sentence who you are, why you chose them, and ask one question about how they buy this today.",
        "customer": "Ask how the last lot did before you offer anything.",
        "referral": "Name the person who sent them in your first sentence.",
    }.get(source, "Call the same day. They have asked others too, and the first useful answer is remembered."), 2 if source in ("found", "customer") else 0, reached[0]["happened_on"] if reached else deal["created_at"][:10] if deal else "")
    step("need", "Agree on what they need", "Write down the use, the size, the quantity for a month, the date, who supplies them today, and how they pay.", 2, lead["received_on"] if known else "")
    step("deal", "Make it a deal", "From here the samples, the quote and the order are kept under Sales, and this plan follows them by itself.", 1, deal["created_at"][:10] if deal else "")
    if not (old and lead["item_id"] and lead["bought_before"]):
        step("sample", "Send a sample or data sheet", "Send exactly what you would deliver, and agree on the day you will ask about it.", 3, min((t["sent_on"] for t in trials), default=""))
        step("result", "Ask how the sample did", "Ask what worked and what didn't, and write it down in their words.", 7, max((t["result_on"] for t in answered), default="") or (today if answered else ""),
             min((t["follow_up_on"] for t in trials if t["result"] == "waiting" and t["follow_up_on"]), default=""))
    step("quote", "Send the quote", "Put price, quantity, delivery date and payment days on one page, with a date until which it holds.", 2, quoted)
    step("follow", "Ask about the quote", "Ask what they compare it with and what would make them decide.", 3, asked[-1]["happened_on"] if asked else "")
    step("order", "Get the purchase order", "Ask for the PO in so many words, and enter it on the deal. That makes the order and counts the lead as won.", 7, deal["closed_at"][:10] or today if deal and deal["stage"] == "won" else "")

    for s in steps:
        mine = lead["steps"].get(s["key"])
        if mine:
            s["done_on"], s["fixed"] = s["done_on"] or mine["done_on"], mine["due_on"] or s["fixed"]
            s["skipped"] = bool(mine["skipped"]) and not s["done_on"]
        for key, name, _, where, advice in REASONS:
            if where == s["key"] and lost.get(key, 0) >= 2:
                s["how"].append(f"{name}: you lost {lost[key]} of {lost_total} leads over this. {advice}")
    if tried and not deal:
        contact = next(s for s in steps if s["key"] == "contact")
        contact["how"].insert(0, f"No answer {tried} {'time' if tried == 1 else 'times'} so far." + (" Four tries are enough. Send one last message, then close the lead." if tried >= 4 else " Try another time of day, or send a message first."))
        contact["fixed"] = contact["fixed"] or after(talk[-1]["happened_on"], TRIES[min(tried, 3) - 1])
    promised = talk[-1]["ask_again_on"] if talk else ""

    # What they need can be known before anyone spoke to them, so that says nothing about the steps before it.
    furthest = max((i for i, s in enumerate(steps) if s["done_on"] and s["key"] != "need"), default=-1)
    day, current = lead["received_on"], True
    for i, s in enumerate(steps):
        if s["done_on"]:
            s["state"], day = "done", max(day, s["done_on"])
        elif s.get("skipped") or i < furthest:
            s["state"] = "skipped"
        else:
            due = s["fixed"] or after(day, s["gap"])
            if current:  # a date agreed with them goes before our own
                due, s["state"], current = (promised if promised >= day else due), "next", False
                s["late"] = due < today
                day = max(due, today)
            else:
                s["state"], due = "later", max(due, day)
                day = due
            s["due_on"] = due
        s.pop("fixed"), s.pop("gap")
    return steps


# ── What won and lost leads teach ─────────────────────────────────────────
def likely_range(won: int, closed: int) -> Tuple[float, float]:
    """Where the true share probably lies, 90 times in 100 (Wilson)."""
    if not closed:
        return 0.0, 1.0
    z, p = 1.645, won / closed
    middle, spread = p + z * z / (2 * closed), z * math.sqrt(p * (1 - p) / closed + z * z / (4 * closed * closed))
    return max(0.0, (middle - spread) / (1 + z * z / closed)), min(1.0, (middle + spread) / (1 + z * z / closed))


def by_chance(won_a: int, n_a: int, won_b: int, n_b: int) -> float:
    """How often a gap at least this unusual comes up when both groups are equally good (Fisher's exact test, two-sided)."""
    won, n = won_a + won_b, n_a + n_b
    ways = lambda k: math.comb(n_a, k) * math.comb(n_b, won - k)  # noqa: E731
    here = ways(won_a)
    return sum(w for k in range(max(0, won - n_b), min(won, n_a) + 1) if (w := ways(k)) <= here) / math.comb(n, won)


def tally(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    won, lost = [r for r in rows if r["outcome"] == "won"], [r for r in rows if r["outcome"] == "lost"]
    closed = len(won) + len(lost)
    enough = closed >= MIN_CLOSED
    low, high = likely_range(len(won), closed)
    return {"won": len(won), "lost": len(lost), "closed": closed, "enough": enough, "rate": len(won) / closed if closed else None, "low": low, "high": high,
            "won_value": round(sum(r["value"] for r in won), 2), "lost_value": round(sum(r["value"] for r in lost), 2)}


def _pct(share: float) -> str:
    return f"{share * 100:.0f}%"


GROUPS = (("source", "Where they came from"), ("product", "What they wanted"), ("state", "Where they are"), ("person", "Who looked after them"), ("size", "Size"))


def groups(rows: Sequence[Dict[str, Any]], key: str) -> List[Dict[str, Any]]:
    """Each group against all the others. A gap counts as clear only if it is unlikely to be luck, allowing for the number of groups looked at."""
    parts: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        parts.setdefault(r[key], []).append(r)
    tested = sum(1 for p in parts.values() if MIN_CLOSED <= len(p) <= len(rows) - MIN_CLOSED)
    out = []
    for name, part in parts.items():
        mine, rest = tally(part), tally([r for r in rows if r[key] != name])
        verdict, chance = "few", None
        if mine["enough"]:
            verdict = "same"
            if rest["enough"]:
                chance = min(1.0, by_chance(mine["won"], mine["closed"], rest["won"], rest["closed"]) * tested)
                if chance < 0.05:
                    verdict = "better" if mine["rate"] > rest["rate"] else "worse"
        out.append({"name": name, **mine, "rest_rate": rest["rate"], "verdict": verdict, "chance": chance})
    return sorted(out, key=lambda g: (-g["closed"], g["name"]))


def compare(rows: Sequence[Dict[str, Any]], good: Callable[[Dict[str, Any]], Optional[bool]]) -> Optional[Dict[str, Any]]:
    """Win rates of the leads where something was done and where it wasn't. None without enough of both."""
    yes, no = tally([r for r in rows if good(r) is True]), tally([r for r in rows if good(r) is False])
    if not (yes["enough"] and no["enough"]):
        return None
    return {"yes": yes, "no": no, "clear": by_chance(yes["won"], yes["closed"], no["won"], no["closed"]) < 0.05 and yes["rate"] > no["rate"]}


def lessons(closed: Sequence[Dict[str, Any]], open_rows: Sequence[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """What to improve, each with its evidence, and what can't be judged yet."""
    out: List[Dict[str, Any]] = []
    unknown: List[str] = []
    typical = median([r["value"] for r in closed if r["outcome"] == "won"] or [0])

    def add(title: str, evidence: str, do: str, worth: float = 0, basis: str = "", where: str = "") -> None:
        out.append({"title": title, "evidence": evidence, "do": do, "worth": round(worth, 2), "basis": basis, "where": where})

    def habit(good: Callable[[Dict[str, Any]], Optional[bool]], title: str, yes: str, no: str, do: str, what: str) -> None:
        c = compare(closed, good)
        if c is None:
            unknown.append(what)
        elif c["clear"]:
            more = (c["yes"]["rate"] - c["no"]["rate"]) * c["no"]["closed"]
            add(title, f"You won {_pct(c['yes']['rate'])} of the {c['yes']['closed']} leads {yes}, and {_pct(c['no']['rate'])} of the {c['no']['closed']} {no}.", do, more * typical,
                f"About {more:.0f} more won, at the usual value of a lead you win. It counts only if this is the cause: they may also have been better leads to begin with.")

    late = [r for r in open_rows if r["late"]]
    if late:
        add(f"{len(late)} open {'lead is' if len(late) == 1 else 'leads are'} waiting for you", f"The next step is past its date. Together they are worth about ₹{_indian(sum(r['value'] for r in late))}.", "Do these first. They are under Leads, To do.", where="todo")
    habit(lambda r: None if r["reply_days"] is None else r["reply_days"] <= 1, "Answer sooner", "you spoke to within a day", "you spoke to later", "Call every new lead the same day. Give each one to a person by name.", "whether answering within a day wins more")
    habit(lambda r: None if not r["has_deal"] else r["sampled"], "Send a sample more often", "that got a sample or data sheet", "that got none", "Send a sample or data sheet before the quote, and agree on the day you will ask about it.", "whether samples win more")
    lost = [r for r in closed if r["outcome"] == "lost"]
    early = [r for r in lost if r["reason"] in ("answer", "unsaid") and r["tries"] < 3]
    if len(early) >= 3:
        add("Don't give up so early", f"{len(early)} leads were closed after fewer than three tries, because they didn't answer or with no reason written down.", "Try four times over two weeks, at different times of day, before you close a lead.")
    never = [r for r in lost if r["tries"] == 0 and not r["has_deal"]]
    if len(never) >= 3:
        add("Some leads were never called", f"{len(never)} leads were lost without one call or message written down.", "Give each new lead to a person, and look at To do every morning.")
    reasons = loss_reasons(closed)
    if reasons and reasons[0]["leads"] >= 3 and reasons[0]["key"] != "unsaid":
        top = reasons[0]
        advice = next((a for k, _, _, _, a in REASONS if k == top["key"]), "Ask the next customers about it before you quote.")
        add(f"Most is lost over: {top['name'].lower()}", f"{top['leads']} of {len(lost)} lost leads, worth ₹{_indian(top['value'])} together.", advice)
    unsaid = next((r for r in reasons if r["key"] == "unsaid"), None)
    if unsaid and unsaid["leads"] >= 3 and unsaid["leads"] * 5 >= len(lost):
        add("Write down why a lead was lost", f"{unsaid['leads']} of {len(lost)} lost leads have no reason.", "Ask every customer who says no for the one thing that decided it.")
    for key, _ in GROUPS:
        for g in groups(closed, key):
            if g["verdict"] not in ("better", "worse") or g["name"] == "Not known":
                continue
            facts = f"{g['won']} of {g['closed']} won, {_pct(g['rate'])}, against {_pct(g['rest_rate'])} for all the others."
            if g["verdict"] == "better":
                add(f"Often won: {g['name']}", facts, {"source": "Put more time here first.", "person": "Ask them to show the others how they do it."}.get(key, "Look for more leads like these."), where="strong")
            else:
                add(f"Often lost: {g['name']}", facts, {"source": "Spend less time and money here, or check these leads better before you quote.", "person": "Look at a few of these leads together. They may have been given the harder ones."}.get(key, "Look at why these were lost before you spend more on them."))
    return out, unknown


def loss_reasons(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    found: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        if r["outcome"] == "lost":
            row = found.setdefault(r["reason"], {"key": r["reason"], "name": reason_name(r["reason"], r["reason_text"]), "leads": 0, "value": 0.0})
            row["leads"] += 1
            row["value"] = round(row["value"] + r["value"], 2)
    return sorted(found.values(), key=lambda r: (-r["leads"], -r["value"]))


def _indian(value: float) -> str:
    whole = f"{round(value):d}"
    head, tail = whole[:-3], whole[-3:]
    return ",".join([*(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", head)), tail]) if head else tail


def months(rows: Sequence[Dict[str, Any]], start: str, end: str) -> List[Dict[str, Any]]:
    out, day = [], dt.date.fromisoformat(start).replace(day=1)
    while day.isoformat() <= end:
        key = day.strftime("%Y-%m")
        mine = [r for r in rows if r["closed_on"][:7] == key]
        out.append({"month": key, "won": sum(r["outcome"] == "won" for r in mine), "lost": sum(r["outcome"] == "lost" for r in mine)})
        day = (day + dt.timedelta(days=32)).replace(day=1)
    return out
