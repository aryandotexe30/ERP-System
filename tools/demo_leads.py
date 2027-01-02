"""Example leads for the demo tape maker: a year of won and lost ones, and a few that wait for the next step. Every business is made up and each lead is marked as an example.

Planted on purpose, so that Leads won and lost has something to find: referrals are won most often, adverts and fairs least, and leads that got an answer within a day are won far more often.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Sequence, Tuple

WON_LOST = {"referral": (10, 4), "manual": (5, 3), "web": (4, 5), "portal": (2, 7), "campaign": (1, 11)}  # source: won, lost
FAST = {"won": 19, "lost": 8}  # how many of them were spoken to within a day
REASONS = ["Price", "They stopped answering", "Price", "Delivery too late", "Price, a trader was cheaper", "They stopped answering", "Bought from someone else", "Price", "Order too small", "Sample opened in the cold"]
FIRST = "Aruvika Tarakesh Nilmani Surabhika Devgira Panchavati Madhurya Omsagar Ratnavel Shilpagram Chitravan Kesarika Vanaraja Indrayu Himkiran".split()
LAST = ["Foods", "Exports", "Cartons", "Logistics", "Garments", "Ceramics", "Couriers", "Furniture"]
TOWNS = [("Pune", "27"), ("Nashik", "27"), ("Ahmedabad", "24"), ("Kolhapur", "27"), ("Surat", "24"), ("Bengaluru", "29")]
TAPES = [("FG-CLR48", 38), ("FG-BRN48", 40), ("FG-CLR72", 58), ("FG-MSK24", 15), ("FG-DST24", 28)]
OPEN: List[Tuple[str, str, str, str, str, int, int, str]] = [  # business, town, source, product, use, quantity, days ago, last outcome
    ("Aruvika Cold Chain", "Nashik", "referral", "FG-CLR48", "Cartons of grapes that stand at 2 degrees", 4000, 4, "interested"), ("Tarakesh Parcel Service", "Pune", "web", "FG-BRN48", "Parcels, about 900 a day", 6000, 1, ""),
    ("Nilmani Wood Works", "Kolhapur", "portal", "FG-MSK24", "Covering edges before polishing", 1500, 6, "no_answer"), ("Devgira Handicrafts", "Surat", "campaign", "", "Export cartons", 0, 12, "reached"),
    ("Chitravan Spices", "Ahmedabad", "portal", "FG-CLR48", "Closing spice boxes", 2500, 0, ""), ("Himkiran Ice Creams", "Pune", "manual", "FG-DST24", "", 800, 9, "interested"),
]


def add_leads(svc: Any, key: Tuple[str, str], people: Sequence[str], items: Dict[str, str]) -> None:
    tid, cid = key
    db, sales, today = svc.db, svc.services["sales"], dt.date.today()
    day = lambda back: (today - dt.timedelta(days=back)).isoformat()  # noqa: E731

    def lead(name: str, place: Tuple[str, str], source: str, sku: str, need: str, qty: int, back: int, person: str) -> str:
        lid = str(svc.create(tid, cid, {"company_name": name, "city": place[0], "state_code": place[1], "source": source, "item_id": items.get(sku), "need": need, "qty": qty, "received_on": day(back), "assigned_to": person, "anyway": True}, person, {"is_sample": 1})["id"])
        db.execute("UPDATE sales_leads SET created_at = ? WHERE tenant_id = ? AND id = ?", (f"{day(back)}T05:30:00+00:00", tid, lid))
        return lid

    for row in db.fetchall("SELECT id, created_at FROM sales_leads WHERE tenant_id = ? AND company_id = ?", (tid, cid)):  # the deals the demo already had
        if not db.fetchone("SELECT id FROM lead_profiles WHERE tenant_id = ? AND id = ?", (tid, row["id"])):
            svc._insert("lead_profiles", {"id": row["id"], "tenant_id": tid, "company_id": cid, "received_on": row["created_at"][:10], "is_sample": 1, "created_at": row["created_at"]})

    plan = [(source, end) for source, (won, lost) in WON_LOST.items() for end in ["won"] * won + ["lost"] * lost]
    plan = [plan[i * 23 % len(plan)] for i in range(len(plan))]  # spread over the year; 23 and 52 share no factor
    seen = {"won": 0, "lost": 0}
    for i, (source, end) in enumerate(plan):
        sku, price = TAPES[i % len(TAPES)]
        person, closed, fast = people[i % len(people)], 340 - i * 6, seen[end] * 5 % (22 if end == "won" else 30) < FAST[end]
        began = closed + 18 + i * 7 % 20
        seen[end] += 1
        lid = lead(f"{FIRST[i % len(FIRST)]} {LAST[i % len(LAST)]}", TOWNS[i % len(TOWNS)], source, sku, "Closing cartons", 400 + i * 370 % 3600, began, person)
        spoke = began - (i % 2 if fast else 3 + i % 5)
        svc.add_contact(tid, cid, lid, {"kind": "call", "outcome": "reached", "happened_on": day(spoke)}, person)
        if end == "lost" and i % 3 == 0:  # lost before it was a deal
            svc.close(tid, cid, lid, REASONS[seen["lost"] % len(REASONS)], person)
            db.execute("UPDATE lead_profiles SET closed_on = ? WHERE tenant_id = ? AND id = ?", (day(closed), tid, lid))
            continue
        deal = svc.convert(tid, cid, lid, person)["deal_id"]
        if end == "won" or i % 2:
            sales.save_trial(tid, cid, deal, {"kind": "sample", "description": "Sample rolls", "qty": "6 rolls", "sent_on": day(spoke - 2)}, person)
        sales.update_opportunity(tid, cid, deal, {"stage": end, **({"lost_reason": REASONS[seen["lost"] % len(REASONS)]} if end == "lost" else {})}, person)
        db.execute("UPDATE sales_opportunities SET created_at = ?, closed_at = ? WHERE tenant_id = ? AND id = ?", (f"{day(spoke - 1)}T06:00:00+00:00", f"{day(closed)}T09:00:00+00:00", tid, deal))

    for i, (name, town, source, sku, need, qty, back, outcome) in enumerate(OPEN):
        lid = lead(name, next(t for t in TOWNS if t[0] == town), source, sku, need, qty, back, people[i % len(people)])
        if outcome:
            svc.add_contact(tid, cid, lid, {"kind": "call", "outcome": outcome, "happened_on": day(max(0, back - 1)), "note": {"interested": "Wants to try it first", "reached": "Will send the sizes"}.get(outcome, "")}, people[i % len(people)])


__all__ = ["add_leads"]
