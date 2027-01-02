"""Keeps a simulation that was played on this company, and checks the planner's warnings against what the simulation knows really happened.

The days themselves are played by tools/simulate_tapes.py. Nothing here invents a figure, and a company that was never simulated has nothing to show.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Sequence

from packages.core.utils import utc_now_iso
from packages.modules.planning.chance import score_ranges

AHEAD = 28  # days in which a warning has to come true


def score(days: Sequence[Dict[str, Any]], bands: Sequence[Dict[str, Any]], warned: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """`bands`: the cash range that was predicted on each day for the four weeks after it. `warned`: the materials that were expected to run out, and in which week.

    Predictions are taken once a week, because those of the next morning are nearly the same. Only those whose time has passed are counted.
    """
    place = {d["day"]: i for i, d in enumerate(days)}
    cash = []
    for b in bands[::7]:
        for week, c in enumerate(b["weeks"]):
            end = place[b["day"]] + 7 * week + 6
            if end < len(days):
                cash.append((c["low"], c["middle"], c["high"], days[end]["figures"]["cash"]))
    right = wrong = 0
    told: Dict[str, List[int]] = {}
    for w in warned:
        for item, _ in w["materials"]:
            told.setdefault(item, []).append(place[w["day"]])
    for w in warned[::7]:
        at = place[w["day"]]
        for item, when in w["materials"]:
            if at + AHEAD < len(days) and when <= days[at + AHEAD]["day"]:
                came = any(item in d["out"] for d in days[at:at + AHEAD + 1])
                right, wrong = right + came, wrong + (not came)
    surprises = ran_out = 0
    for i, d in enumerate(days):
        for item in d["out"]:
            if i and item not in days[i - 1]["out"]:
                ran_out += 1
                surprises += not any(i - AHEAD <= t < i for t in told.get(item, []))
    found = score_ranges(cash)
    return {"cash": {k: found[k] for k in ("tests", "inside")}, "materials": {"warnings": right + wrong, "right": right, "ran_out": ran_out, "surprises": surprises}}


class SimulationMixin:
    db: Any

    def save_simulation(self, tid: str, cid: str, record: Dict[str, Any]) -> None:
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM plan_simulations WHERE tenant_id = ? AND company_id = ?", (tid, cid))
            self.db.execute("INSERT INTO plan_simulations (tenant_id, company_id, values_json, created_at) VALUES (?, ?, ?, ?)", (tid, cid, json.dumps(record, ensure_ascii=False), utc_now_iso()))

    def simulation(self, tid: str, cid: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT values_json FROM plan_simulations WHERE tenant_id = ? AND company_id = ?", (tid, cid))
        return {"played": True, **json.loads(row["values_json"])} if row else {"played": False}

    def was_simulated(self, tid: str, cid: str) -> Dict[str, Any]:
        return {"played": bool(self.db.fetchone("SELECT company_id FROM plan_simulations WHERE tenant_id = ? AND company_id = ?", (tid, cid)))}
