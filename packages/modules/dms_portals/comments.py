from __future__ import annotations

from typing import Any, Dict, List

from packages.modules.dms_portals.common import Actor, json, new_id, required, text, utc_now_iso
from packages.modules.dms_portals.notifications import NotificationsMixin


class CommentsMixin(NotificationsMixin):
    """Conversations on records and documents, with @mentions."""

    def people(self, tid: str) -> List[Dict[str, str]]:
        """Names to mention. Names only, because everyone who is signed in may read them."""
        return self.db.fetchall("SELECT id, full_name AS name FROM core_users WHERE tenant_id = ? AND is_active = 1 ORDER BY full_name", (tid,))

    def _subject(self, tid: str, cid: str, who: Actor, kind: Any, record_id: Any) -> Dict[str, Any]:
        """The record or document a comment belongs to, if this person may see it."""
        if text(kind) == "document":
            doc = self._document(tid, cid, who, record_id)
            return {"type": "document", "id": doc["id"], "label": "Document", "number": doc["title"], "name": "", "link": f"#/module/documents/all?open={doc['id']}"}
        return self.record(tid, cid, who, kind, record_id)

    def record_panel(self, tid: str, cid: str, who: Actor, kind: str, record_id: str) -> Dict[str, Any]:
        """Everything the "Notes and files" window needs for one record."""
        record = self._subject(tid, cid, who, kind, record_id)
        return {"record": record, "comments": self._comments(tid, who, record), "documents": [] if record["type"] == "document" else self.record_documents(tid, cid, who, record)}

    def _comments(self, tid: str, who: Actor, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        names = self._names(tid)
        rows = self._rows("dms_comments", tid, "created_at, id", entity_type=record["type"], entity_id=record["id"])
        return [{"id": r["id"], "author": names.get(r["created_by"], "Someone who left"), "mine": r["created_by"] == who.id, "created_at": r["created_at"], "edited": bool(r["edited_at"]),
                 "deleted": bool(r["deleted_at"]), "body": "" if r["deleted_at"] else r["body"], "mentions": [names[m] for m in json.loads(r["mentions_json"]) if m in names]} for r in rows]

    def add_comment(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        required(data, body="A comment")
        with self.db.transaction(tid):
            record = self._subject(tid, cid, who, data.get("entity_type"), data.get("entity_id"))
            body = text(data["body"], 4000)
            mentioned = self._mentioned(tid, body)
            comment_id = new_id("cmt")
            self._insert("dms_comments", {"id": comment_id, "tenant_id": tid, "company_id": cid, "entity_type": record["type"], "entity_id": record["id"],
                                          "body": body, "mentions_json": mentioned, "created_by": who.id, "created_at": utc_now_iso()})
            blocked = self._tell_mentioned(tid, cid, who, record, comment_id, body, mentioned)
        return {"id": comment_id, "not_told": blocked}

    def _mentioned(self, tid: str, body: str) -> List[str]:
        """People whose full name follows an @. The longest name wins, so @Priya Sharma Rao never also calls Priya Sharma."""
        left, found = body.lower(), []
        for person in sorted(self.people(tid), key=lambda p: -len(p["name"])):
            tag = "@" + person["name"].lower()
            if tag in left:
                found.append(person["id"])
                left = left.replace(tag, " ")
        return found

    def _tell_mentioned(self, tid: str, cid: str, who: Actor, record: Dict[str, Any], comment_id: str, body: str, ids: List[str]) -> List[str]:
        """Notify each person who may see the record. Returns the names of those who may not."""
        told, blocked = [], []
        for uid in ids:
            user = self.auth.get_user(tid, uid)
            if uid == who.id or not user:
                continue
            try:
                self._subject(tid, cid, self.actor(user), record["type"], record["id"])
                told.append(uid)
            except (KeyError, PermissionError, ValueError):
                blocked.append(user["full_name"])
        if told:
            self.notice(tid, cid, "mention", {"who": who.name, "record": f"{record['label']} {record['number']}", "text": body[:240]},
                        user_ids=told, link=f"#/module/inbox/notes?type={record['type']}&id={record['id']}", ref_id=comment_id)
        return blocked

    def _own_comment(self, tid: str, cid: str, who: Actor, comment_id: str) -> Dict[str, Any]:
        row = self._get("dms_comments", tid, cid, comment_id, "Comment")
        self._subject(tid, cid, who, row["entity_type"], row["entity_id"])
        if row["created_by"] != who.id or row["deleted_at"]:
            raise PermissionError("You can only change your own comments")
        return row

    def edit_comment(self, tid: str, cid: str, who: Actor, comment_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        required(data, body="A comment")
        with self.db.transaction(tid):
            row = self._own_comment(tid, cid, who, comment_id)
            body = text(data["body"], 4000)
            mentioned = self._mentioned(tid, body)
            self._update("dms_comments", tid, row["id"], {"body": body, "mentions_json": mentioned, "edited_at": utc_now_iso()})
            fresh = [m for m in mentioned if m not in json.loads(row["mentions_json"])]
            blocked = self._tell_mentioned(tid, cid, who, self._subject(tid, cid, who, row["entity_type"], row["entity_id"]), row["id"], body, fresh)
            self._log(tid, who.id, "comment_edited", "dms_comment", row["id"], {"was": row["body"]})
        return {"id": row["id"], "not_told": blocked}

    def delete_comment(self, tid: str, cid: str, who: Actor, comment_id: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._own_comment(tid, cid, who, comment_id)
            self._update("dms_comments", tid, row["id"], {"deleted_at": utc_now_iso()})
            self._log(tid, who.id, "comment_deleted", "dms_comment", row["id"], {"was": row["body"]})
        return {"deleted": True}

    def recent_conversations(self, tid: str, cid: str, who: Actor) -> List[Dict[str, Any]]:
        """The latest comment on each record this person may see."""
        names, seen, out = self._names(tid), set(), []
        rows = self.db.fetchall("SELECT * FROM dms_comments WHERE tenant_id = ? AND company_id = ? AND deleted_at IS NULL ORDER BY created_at DESC, id LIMIT 400", (tid, cid))
        for r in rows:
            key = (r["entity_type"], r["entity_id"])
            if key in seen:
                continue
            seen.add(key)
            try:
                record = self._subject(tid, cid, who, *key)
            except (KeyError, PermissionError, ValueError):
                continue
            out.append({"record": record, "author": names.get(r["created_by"], ""), "body": r["body"][:200], "created_at": r["created_at"]})
            if len(out) == 50:
                break
        return out
