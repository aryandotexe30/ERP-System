from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from packages.modules.support_cmms.common import choice, new_id, required, text
from packages.modules.support_cmms.tickets import TicketsMixin

_COMMON = set("a an and are at be by can do does for from has have how in is it its my no not of on or our the this to was what when why with you your".split())


def _words(value: str) -> List[str]:
    """Words worth matching, cut short so that 'leaking' and 'leak' meet."""
    return [w[:5] for w in re.findall(r"\w+", value.lower()) if len(w) > 1 and w not in _COMMON]


class KnowledgeMixin(TicketsMixin):
    """What the team has learned, so the same problem is solved faster the next time."""

    def list_articles(self, tid: str, cid: str, query: str = "") -> List[Dict[str, Any]]:
        if text(query):
            return self.search_articles(tid, cid, query, everything=True)
        return self._article_rows(tid, self._rows("cmms_articles", tid, "updated_at DESC", company_id=cid))

    def _article_rows(self, tid: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        items = {i: self.inventory.get_item(tid, i) or {} for i in {r["item_id"] for r in rows if r["item_id"]}}
        names = self._names(tid, (r["updated_by"] for r in rows))
        return [{**r, "item_name": items.get(r["item_id"], {}).get("name", ""), "updated_by_name": names[r["updated_by"]]} for r in rows]

    def search_articles(self, tid: str, cid: str, query: str, item_id: Optional[str] = None, everything: bool = False) -> List[Dict[str, Any]]:
        """Best match first. A word in the title counts most, and an article about the same item is preferred."""
        wanted = set(_words(query))
        scored = []
        for a in self._rows("cmms_articles", tid, "updated_at DESC", company_id=cid):
            if a["status"] != "published" and not everything:
                continue
            title, keywords, body = (set(_words(a[k])) for k in ("title", "keywords", "body"))
            score = 5 * len(wanted & title) + 4 * len(wanted & keywords) + len(wanted & body)
            if score:
                scored.append((score + (3 if item_id and a["item_id"] == item_id else 0) + min(a["helped"], 5) / 10, a))
        scored.sort(key=lambda s: -s[0])
        return self._article_rows(tid, [a for score, a in scored if everything or score >= 4])

    def get_article(self, tid: str, cid: str, article_id: str) -> Dict[str, Any]:
        return self._article_rows(tid, [self._get("cmms_articles", tid, article_id, "Article", cid)])[0]

    def save_article(self, tid: str, cid: str, article_id: Optional[str], data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, title="Title", body="What to do")
        values = {
            "title": text(data["title"]), "body": text(data["body"]), "keywords": text(data.get("keywords")), "updated_by": actor, "updated_at": self.now(),
            "item_id": self._item(tid, cid, data["item_id"])["id"] if text(data.get("item_id")) else None, "status": choice(data.get("status") or "published", "Status", ("draft", "published", "archived")),
        }
        with self.db.transaction(tid):
            if article_id:
                self._get("cmms_articles", tid, article_id, "Article", cid)
                self._update("cmms_articles", tid, article_id, values)
            else:
                ticket_id = self._get("cmms_tickets", tid, data["ticket_id"], "Ticket", cid)["id"] if text(data.get("ticket_id")) else None
                article_id = new_id("kba")
                self._insert("cmms_articles", {"id": article_id, "tenant_id": tid, "company_id": cid, **values, "ticket_id": ticket_id, "created_at": self.now()})
            self._log(tid, actor, "article_saved", "cmms_article", article_id, {"title": values["title"]})
        return self.get_article(tid, cid, article_id)

    def article_helped(self, tid: str, cid: str, article_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("cmms_articles", tid, article_id, "Article", cid, lock=True)
            self._update("cmms_articles", tid, article_id, {"helped": row["helped"] + 1})
        return self.get_article(tid, cid, article_id)
