"""AI explains the calculated figures and answers questions on them. It never calculates, and each figure it writes is checked against ours."""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
from decimal import Decimal
from typing import Any, Dict, List, Set

from packages.core.utils import new_id, to_decimal, utc_now_iso

logger = logging.getLogger("erp.insights")
STUCK_AFTER = dt.timedelta(minutes=15)

INSTRUCTIONS = """You help the owner of a small Indian business understand their own figures. The material holds an analysis that the ERP calculated from the ledger, and sometimes a question from the owner.

Explain in plain, short sentences why the business made or lost this money, and what to do first. If there is a question, answer it.
Use only figures from the material and copy them exactly. Write amounts as ₹12,34,567 and shares with a % sign. Do not calculate new figures, and do not guess at causes the figures don't show: say what the owner should check instead.
Say so when a caution in the material makes a figure doubtful. Call an estimate an estimate. Keep to business: no comments on people."""

SCHEMA: Dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["answer", "points", "first_steps"],
    "properties": {
        "answer": {"type": "string", "description": "The main answer in two to four sentences"},
        "points": {"type": "array", "items": {"type": "string"}, "description": "At most five causes, the largest first"},
        "first_steps": {"type": "array", "items": {"type": "string"}, "description": "At most four things to do, in order"},
    },
}

AMOUNT = re.compile(r"(?:₹|Rs\.?|INR)\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(lakhs?|crores?|L\b|Cr\b|K\b)?|(\d+(?:,\d+)*(?:\.\d+)?)\s*(%|per ?cent|lakhs?|crores?)", re.IGNORECASE)
UNITS = {"l": 100000, "k": 1000, "c": 10000000}
ANY_NUMBER = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")


def _known(value: Any, out: Set[Decimal]) -> Set[Decimal]:
    if isinstance(value, dict):
        for v in value.values():
            _known(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _known(v, out)
    elif isinstance(value, str):
        out.update(to_decimal(n.replace(",", "")) for n in ANY_NUMBER.findall(value))
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        out.add(abs(to_decimal(value)))
    return out


def unknown_figures(text: str, material: Any) -> List[str]:
    """Amounts and percentages in the text that are not in the material, allowing for rounding to the digits shown."""
    known = _known(material, set())
    out = []
    for m in AMOUNT.finditer(text):
        digits, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        digits = digits.replace(",", "")
        scale = Decimal(UNITS.get((unit or "").lower()[:1], 1)) if not (unit or "").lower().startswith("per") else Decimal(1)
        value = Decimal(digits) * scale
        slack = scale / (10 ** len(digits.partition(".")[2])) / 2
        if not any(abs(value - k) <= slack for k in known):
            out.append(m.group(0).strip())
    return out


class ExplainMixin:
    db: Any
    services: Dict[str, Any]
    review: Any

    def ai_state(self, tid: str, user: Dict[str, Any]) -> str:
        ai = self.services.get("ai")
        return ai.why_not(tid, ai.actor(user)) if ai else "AI is not installed."

    def _material(self, tid: str, cid: str, start: str, end: str, compare: str, question: str) -> Dict[str, Any]:
        full = self.review(tid, cid, start, end, compare)
        areas = {name: {"headline": a["headline"], "points": a["points"], "largest": a.get("rows", [])[:8], "smallest": a.get("rows", [])[8:][-4:], "steps": a.get("steps", [])} for name, a in full.pop("areas").items()}
        return {"question": question, "analysis": full, "areas": areas}

    def ask(self, tid: str, cid: str, user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        reason = self.ai_state(tid, user)
        if reason:
            raise ValueError(reason)
        question = str(data.get("question") or "").strip()[:500]
        start, end, compare = str(data.get("start") or ""), str(data.get("end") or ""), str(data.get("compare") or "before")
        material = self._material(tid, cid, start, end, compare, question)
        answer_id = new_id("ans")
        with self.db.transaction(tid):
            self.db.execute(
                "INSERT INTO insights_answers (id, tenant_id, company_id, user_id, start_date, end_date, question, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?)",
                (answer_id, tid, cid, user["id"], start, end, question, utc_now_iso()))
        threading.Thread(target=self._run, args=(tid, answer_id, user, material), name="insights-ask", daemon=True).start()
        return {"id": answer_id}

    def _run(self, tid: str, answer_id: str, user: Dict[str, Any], material: Dict[str, Any]) -> None:
        status, error, result = "done", "", {}
        try:
            ai = self.services["ai"]
            said = ai.ask(tid, ai.actor(user), "explain_profit", INSTRUCTIONS, json.dumps(material, ensure_ascii=False), schema=SCHEMA)
            facts = {k: v for k, v in material.items() if k != "question"}  # a figure in the question proves nothing
            check = lambda text: {"text": str(text), "unknown": unknown_figures(str(text), facts)}  # noqa: E731
            result = {"answer": check(said["answer"]), "points": [check(p) for p in said["points"][:5]], "first_steps": [check(p) for p in said["first_steps"][:4]]}
        except (ValueError, PermissionError) as exc:
            status, error = "failed", str(exc)
        except Exception:
            logger.exception("Explaining the figures failed")
            status, error = "failed", "Something went wrong while reading the answer. Try again."
        with self.db.transaction(tid):
            self.db.execute("UPDATE insights_answers SET status = ?, error = ?, result_json = ? WHERE tenant_id = ? AND id = ?", (status, error, json.dumps(result, ensure_ascii=False), tid, answer_id))

    def answer(self, tid: str, cid: str, user_id: str, answer_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM insights_answers WHERE tenant_id = ? AND company_id = ? AND user_id = ? AND id = ?", (tid, cid, user_id, answer_id))
        if not row:
            raise KeyError("Answer not found")
        if row["status"] == "running" and dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(row["created_at"]) > STUCK_AFTER:
            row["status"], row["error"] = "failed", "The ERP was restarted before this finished. Ask again."
        return {"id": row["id"], "question": row["question"], "status": row["status"], "error": row["error"], "result": json.loads(row["result_json"])}
