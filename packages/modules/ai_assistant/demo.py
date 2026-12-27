from __future__ import annotations

import datetime as dt
from typing import Any, List

from packages.modules.dms_portals.common import new_id, utc_now_iso


def load_sample_data(svc: Any, tid: str, cid: str, user_id: str) -> None:
    """Two made-up pieces of research, marked as examples on every screen. No key is stored and nothing is looked up."""
    day = lambda back: (dt.date.today() - dt.timedelta(days=back)).isoformat()  # noqa: E731

    def page(name: str, title: str, dated: str, old: bool = False) -> dict:
        return {"url": f"https://example.com/{name}", "site": "example.com", "title": f"Example page: {title}", "dated": dated, "old": old}

    def fact(heading: str, words: str, sources: List[int], unsure: bool = False, kind: str = "finding") -> dict:
        return {"kind": kind, "heading": heading, "text": words, "unsure": unsure, "sources": sources}

    examples = [
        ("competitors", "Makers of 1 HP monoblock pumps who sell around Pune", {
            "sources": [page("pumps-a", "Specimen Pumps price list", day(24)), page("pumps-b", "Placeholder Motors products", day(61)), page("pumps-c", "Sample dealer catalogue", day(520), True)],
            "findings": [
                fact("Who sells there", "Specimen Pumps lists a 1 HP monoblock pump at ₹5,480 before GST, with an 18 month warranty.", [0]),
                fact("Who sells there", "Placeholder Motors sells 1 HP and 2 HP pumps through dealers in Pune and Satara. It does not publish prices.", [1]),
                fact("Who sells there", "A dealer catalogue shows a third brand at ₹4,950. The page is old, so the price has probably changed.", [2], unsure=True),
                fact("Could not confirm", "How many pumps either business sells in a year.", [], kind="gap"),
                fact("Worth thinking about", "Both rivals print the warranty on the first page. Yours could be shown on every quotation.", [], kind="idea")]}),
        ("prices", "MS sheet 2 mm, price per kg in Maharashtra", {
            "sources": [page("steel-1", "Sample steel market report", day(6)), page("steel-2", "Example stockist rates", day(9))],
            "findings": [
                fact("Published prices", "One market report gives ₹66 to ₹69 per kg before GST, at Mumbai.", [0]),
                fact("Published prices", "A stockist in Pune shows ₹70.50 per kg before GST for lots under one tonne.", [1]),
                fact("Could not confirm", "Prices delivered to the factory.", [], kind="gap")]}),
    ]
    for topic, question, result in examples:
        svc._insert("ai_research", {"id": new_id("air"), "tenant_id": tid, "company_id": cid, "topic": topic, "question": question, "status": "done", "result_json": result, "is_example": True,
                                    "created_by": user_id, "created_at": utc_now_iso(), "finished_at": utc_now_iso()})
