"""AI reads the calculated outlook, explains it and proposes what-ifs. It never calculates: the ERP plays every what-if itself."""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
from typing import Any, Dict

from packages.core.utils import new_id, utc_now_iso
from packages.modules.insights.explain import STUCK_AFTER, unknown_figures

logger = logging.getLogger("erp.planning")

INSTRUCTIONS = """You help the owner of a small Indian factory prepare for the next 13 weeks. The material holds an outlook that the ERP calculated from its own records: expected cash with a low and a high case, risks with their chance and cost in rupees, products made to stock or to order, and how often earlier predictions were right. It can also hold a question from the owner.

Say in plain, short sentences what matters most and how the risks hang together, for example a late payer and a cash gap in the same weeks. If there is a question, answer it. Then name what to do first.
Use only figures from the material and copy them exactly. Write amounts as ₹12,34,567 and chances with a % sign. Do not calculate new figures. Say so when a risk is marked rough. A chance is not a certainty: never promise an outcome.
Propose up to three what-ifs that would test the owner's biggest worries. The ERP will calculate them, so don't guess their result. Keep to business: no comments on people."""

CHANGES = {"sales": "Change in quantity sold, %", "prices": "Change in selling prices, %", "costs": "Change in material prices, %", "late_days": "Customers pay this many days later", "wait_days": "Deliveries from suppliers take this many days longer", "down_weeks": "Weeks the machines stand still"}
SCHEMA: Dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["answer", "points", "first_steps", "what_ifs"],
    "properties": {
        "answer": {"type": "string", "description": "The main answer in two to four sentences"},
        "points": {"type": "array", "items": {"type": "string"}, "description": "At most five risks and how they hang together, the largest first"},
        "first_steps": {"type": "array", "items": {"type": "string"}, "description": "At most four things to do, in order"},
        "what_ifs": {"type": "array", "description": "At most three. Zero for what doesn't change", "items": {
            "type": "object", "additionalProperties": False, "required": ["title", *CHANGES], "properties": {"title": {"type": "string"}, **{k: {"type": "number", "description": v} for k, v in CHANGES.items()}}}},
    },
}
LIMITS = {"sales": (-100, 300), "prices": (-90, 300), "costs": (-90, 300), "late_days": (-365, 365), "wait_days": (0, 365), "down_weeks": (0, 13)}


class ExplainMixin:
    db: Any
    services: Dict[str, Any]
    outlook: Any
    record: Any

    def ai_state(self, tid: str, user: Dict[str, Any]) -> str:
        """Why AI can't be used now, in words to show, or an empty text."""
        ai = self.services.get("ai")
        return str(ai.why_not(tid, ai.actor(user))) if ai else "AI is not installed."

    def ask(self, tid: str, cid: str, user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        reason = self.ai_state(tid, user)
        if reason:
            raise ValueError(reason)
        question = str(data.get("question") or "").strip()[:500]
        look = self.outlook(tid, cid)
        checked = self.record(tid, cid)
        percent = lambda v: f"{v * 100:.0f}%"  # noqa: E731
        facts = {
            **{k: look[k] for k in ("today", "floor", "cash_now", "running", "weeks", "lowest", "received_30", "owed", "sales", "late", "changes")}, "chance_cash_falls_below_floor": percent(look["below"]),
            "risks": [{**{k: r[k] for k in ("title", "cost", "means", "do", "assumes", "when", "rough")}, "chance": percent(r["chance"])} for r in look["risks"][:15]],
            "customers": [{**{k: b[k] for k in ("name", "owed", "overdue", "terms", "late", "sales")}, "share_of_sales": percent(b["share"]), "chance_very_late": percent(b["very_late"])} for b in look["buyers"][:10]],
            "stock_or_order": [{"name": s["name"], "now": s["now"], "chance_it_changes_in_3_months": percent(s["chance"])} for s in look["switches"][:15]],
            "how_often_right": {k: {x: y for x, y in v.items() if x != "rows"} for k, v in checked.items()},
        }
        answer_id = new_id("ans")
        with self.db.transaction(tid):
            self.db.execute("INSERT INTO plan_answers (id, tenant_id, company_id, user_id, question, status, created_at) VALUES (?, ?, ?, ?, ?, 'running', ?)", (answer_id, tid, cid, user["id"], question, utc_now_iso()))
        threading.Thread(target=self._run, args=(tid, answer_id, user, question, facts), name="planning-ask", daemon=True).start()
        return {"id": answer_id}

    def _run(self, tid: str, answer_id: str, user: Dict[str, Any], question: str, facts: Dict[str, Any]) -> None:
        status, error, result = "done", "", {}
        try:
            ai = self.services["ai"]
            said = ai.ask(tid, ai.actor(user), "explain_outlook", INSTRUCTIONS, json.dumps({"question": question, "outlook": facts}, ensure_ascii=False), schema=SCHEMA)
            check = lambda text: {"text": str(text), "unknown": unknown_figures(str(text), facts)}  # noqa: E731
            tries = []
            for w in said["what_ifs"][:3]:
                values = {k: max(low, min(high, float(w[k]))) for k, (low, high) in LIMITS.items()}
                if any(values.values()):
                    tries.append({"title": str(w["title"])[:120], "values": values})
            result = {"answer": check(said["answer"]), "points": [check(p) for p in said["points"][:5]], "first_steps": [check(p) for p in said["first_steps"][:4]], "what_ifs": tries}
        except (ValueError, PermissionError) as exc:
            status, error = "failed", str(exc)
        except Exception:
            logger.exception("Explaining the outlook failed")
            status, error = "failed", "Something went wrong while reading the answer. Try again."
        with self.db.transaction(tid):
            self.db.execute("UPDATE plan_answers SET status = ?, error = ?, result_json = ? WHERE tenant_id = ? AND id = ?", (status, error, json.dumps(result, ensure_ascii=False), tid, answer_id))

    def answer(self, tid: str, cid: str, user_id: str, answer_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM plan_answers WHERE tenant_id = ? AND company_id = ? AND user_id = ? AND id = ?", (tid, cid, user_id, answer_id))
        if not row:
            raise KeyError("Answer not found")
        if row["status"] == "running" and dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(row["created_at"]) > STUCK_AFTER:
            row["status"], row["error"] = "failed", "The ERP was restarted before this finished. Ask again."
        return {"id": row["id"], "status": row["status"], "error": row["error"], "result": json.loads(row["result_json"])}
