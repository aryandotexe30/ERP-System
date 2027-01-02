from __future__ import annotations

import base64
import datetime as dt
import json
from typing import Any, Dict, List, Optional

from packages.modules.hrms.common import HRBase, choice, decode_file, flag, iso_date, new_id, number, optional_date, required, text, to_decimal, utc_now_iso

DOCUMENT_KINDS = ("aadhaar", "pan", "photo", "address", "education", "experience", "contract", "licence", "medical", "visa", "bank", "letter", "certificate", "other")
ASSET_KINDS = ("laptop", "phone", "sim", "vehicle", "tools", "uniform", "id_card", "keys", "furniture", "other")
DEFAULT_CHECKLISTS: Dict[str, List[Dict[str, Any]]] = {
    "joining": [
        {"title": "Collect Aadhaar, PAN, photo and bank details", "days": 0}, {"title": "Sign the appointment letter", "days": 0}, {"title": "Add UAN and ESI number, or register the person", "days": 7},
        {"title": "Collect the PF and gratuity nomination forms", "days": 7}, {"title": "Register on the attendance device", "days": 1}, {"title": "Give the ID card, tools and login", "days": 1},
        {"title": "Safety training and introduction to the team", "days": 3}, {"title": "Talk about the first month", "days": 30}],
    "leaving": [
        {"title": "Accept the resignation in writing", "days": -30}, {"title": "Hand over work and files", "days": -2}, {"title": "Return company things", "days": 0}, {"title": "Close logins and the attendance device entry", "days": 0},
        {"title": "Pay the final settlement within two working days", "days": 2}, {"title": "Give the relieving and experience letter", "days": 2}, {"title": "Record the date of leaving with PF and ESI", "days": 10}],
}


class RecordsMixin(HRBase):
    """Documents with expiry dates, joining and leaving checklists, and things handed out to people."""

    # ── Documents ──────────────────────────────────────────────────────────
    def add_document(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str, own: bool = False) -> Dict[str, Any]:
        required(data, kind="Type", name="Name")
        kind, digits = choice(data["kind"], "Type", DOCUMENT_KINDS), text(data.get("number"))
        if kind == "aadhaar" and sum(c.isdigit() for c in digits) > 4:
            raise ValueError("Write only the last four digits of the Aadhaar number")
        file = decode_file(data["file"]) if data.get("file") else None
        if own and not file:
            raise ValueError("Choose a file")
        doc_id = new_id("doc")
        with self.db.transaction(tid):
            self._employee(tid, employee_id, cid)
            self._insert("hrms_documents", {
                "id": doc_id, "tenant_id": tid, "company_id": cid, "employee_id": employee_id, "kind": kind, "name": text(data["name"]), "number": digits, "expires_on": optional_date(data.get("expires_on"), "Expiry date"),
                **({"file_key": f"hrms/documents/{doc_id}", "file_name": file[1], "file_type": file[2]} if file else {}), "shared": 1 if own else flag(data.get("shared", True)), "added_by": actor, "created_at": utc_now_iso()})
            if data.get("replaces") and not own:  # a renewed licence takes the place of the old one
                self._remove_document(tid, self._get("hrms_documents", tid, data["replaces"], "Document", cid))
            if file:
                self.storage.put(tid, f"hrms/documents/{doc_id}", file[0], file[2])
            self._log(tid, actor, "document.added", "hrms_employee", employee_id, {"kind": kind})
        return self._document_view(tid, self._get("hrms_documents", tid, doc_id, "Document"))

    def _document_view(self, tid: str, row: Dict[str, Any]) -> Dict[str, Any]:
        return {**{k: row[k] for k in ("id", "employee_id", "kind", "name", "number", "expires_on", "file_name", "created_at")}, "has_file": bool(row["file_key"]), "shared": bool(row["shared"])}

    def list_documents(self, tid: str, employee_id: str, own: bool = False) -> List[Dict[str, Any]]:
        return [self._document_view(tid, d) for d in self._rows("hrms_documents", tid, "kind, created_at", employee_id=employee_id) if d["shared"] or not own]

    def document_file(self, tid: str, cid: str, doc_id: str, employee_id: Optional[str] = None) -> Dict[str, Any]:
        """The stored file. With employee_id, only that person's own shared documents."""
        d = self._get("hrms_documents", tid, doc_id, "Document", cid)
        if employee_id is not None and (d["employee_id"] != employee_id or not d["shared"]):
            raise KeyError("Document not found")
        return self._stored(tid, d)

    def _stored(self, tid: str, row: Dict[str, Any]) -> Dict[str, Any]:
        if not row["file_key"]:
            raise KeyError("No file was added")
        return {"filename": row["file_name"], "content_type": row["file_type"], "content": base64.b64encode(self.storage.get(tid, row["file_key"])).decode("ascii")}

    def _remove_document(self, tid: str, d: Dict[str, Any]) -> None:
        self.db.execute("DELETE FROM hrms_documents WHERE tenant_id = ? AND id = ?", (tid, d["id"]))
        if d["file_key"]:
            self.storage.delete(tid, d["file_key"])

    def remove_document(self, tid: str, cid: str, doc_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            d = self._get("hrms_documents", tid, doc_id, "Document", cid)
            self._remove_document(tid, d)
            self._log(tid, actor, "document.removed", "hrms_employee", d["employee_id"], {"kind": d["kind"]})
        return {"status": "removed"}

    def expiring(self, tid: str, cid: str, days: int = 60) -> List[Dict[str, Any]]:
        """Documents and training certificates of current staff that have run out or soon will."""
        until = (self.today(tid, cid) + dt.timedelta(days=days)).isoformat()
        people = {e["id"]: e["full_name"] for e in self._rows("hrms_employees", tid, company_id=cid, status="active")}
        found = [{"employee_id": d["employee_id"], "full_name": people[d["employee_id"]], "what": d["name"], "date": d["expires_on"]}
                 for d in self._between("hrms_documents", tid, "expires_on", "", until, company_id=cid) if d["employee_id"] in people]
        return found + [{"employee_id": c["employee_id"], "full_name": people[c["employee_id"]], "what": f"{c['title']} (training)", "date": c["expires_on"]} for c in self._running_out(tid, cid, until) if c["employee_id"] in people]

    # ── Joining and leaving ────────────────────────────────────────────────
    def get_checklists(self, tid: str, cid: str) -> Dict[str, List[Dict[str, Any]]]:
        saved = {r["kind"]: json.loads(r["items_json"]) for r in self._rows("hrms_checklists", tid, company_id=cid)}
        return {**DEFAULT_CHECKLISTS, **saved}

    def save_checklist(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, List[Dict[str, Any]]]:
        kind = choice(data.get("kind"), "Checklist", DEFAULT_CHECKLISTS)
        items = [{"title": text(i.get("title")), "days": int(number(i.get("days") or 0, "Days", -365, maximum=365))} for i in data.get("items") or [] if text(i.get("title"))]
        if not items:
            raise ValueError("Add at least one step")
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM hrms_checklists WHERE tenant_id = ? AND company_id = ? AND kind = ?", (tid, cid, kind))
            self._insert("hrms_checklists", {"id": new_id("chk"), "tenant_id": tid, "company_id": cid, "kind": kind, "items_json": items, "updated_at": utc_now_iso()})
            self._log(tid, actor, "checklist.saved", "hrms_checklist", kind)
        return self.get_checklists(tid, cid)

    def start_checklist(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> List[Dict[str, Any]]:
        """Copy the company's checklist to one person, with due dates counted from joining or leaving."""
        kind = choice(data.get("kind"), "Checklist", DEFAULT_CHECKLISTS)
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            base = e["joined_on"] if kind == "joining" else e["exit_date"]
            if not base:
                raise ValueError("Set the last working day first")
            if self._rows("hrms_tasks", tid, employee_id=employee_id, kind=kind):
                raise ValueError("This checklist has already been started")
            for n, item in enumerate(self.get_checklists(tid, cid)[kind]):
                due = dt.date.fromisoformat(base) + dt.timedelta(days=item["days"])
                self._insert("hrms_tasks", {"id": new_id("tsk"), "tenant_id": tid, "company_id": cid, "employee_id": employee_id, "kind": kind, "title": item["title"],
                                            "due_on": due.isoformat(), "position": n, "created_at": utc_now_iso()})
        return self.list_tasks(tid, employee_id)

    def list_tasks(self, tid: str, employee_id: str) -> List[Dict[str, Any]]:
        return [{k: t[k] for k in ("id", "kind", "title", "due_on", "done_on")} for t in self._rows("hrms_tasks", tid, "kind DESC, position", employee_id=employee_id)]

    def set_task(self, tid: str, cid: str, task_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._get("hrms_tasks", tid, task_id, "Step", cid)
            done = flag(data.get("done", True))
            self._update("hrms_tasks", tid, task_id, {"done_on": self.today(tid, cid).isoformat() if done else None, "done_by": actor if done else None})
        return {"status": "saved"}

    def open_tasks(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Steps that are due within a week, or late."""
        until = (self.today(tid, cid) + dt.timedelta(days=7)).isoformat()
        names = {e["id"]: e["full_name"] for e in self._rows("hrms_employees", tid, company_id=cid)}
        return [{"id": t["id"], "employee_id": t["employee_id"], "full_name": names[t["employee_id"]], "title": t["title"], "due_on": t["due_on"], "kind": t["kind"]}
                for t in self._between("hrms_tasks", tid, "due_on", "", until, company_id=cid) if not t["done_on"]]

    def _joined(self, tid: str, cid: str, employee_id: str, joined_on: str, actor: str) -> None:
        if joined_on >= (self.today(tid, cid) - dt.timedelta(days=30)).isoformat():  # not for old staff who are being entered
            self.start_checklist(tid, cid, employee_id, {"kind": "joining"}, actor)

    def _exit_started(self, tid: str, cid: str, employee_id: str, last: str, actor: str) -> None:
        self._exit_cancelled(tid, employee_id)
        if not self._rows("hrms_tasks", tid, employee_id=employee_id, kind="leaving"):
            self.start_checklist(tid, cid, employee_id, {"kind": "leaving"}, actor)

    def _exit_cancelled(self, tid: str, employee_id: str) -> None:
        if not any(t["done_on"] for t in self._rows("hrms_tasks", tid, employee_id=employee_id, kind="leaving")):
            self.db.execute("DELETE FROM hrms_tasks WHERE tenant_id = ? AND employee_id = ? AND kind = 'leaving'", (tid, employee_id))

    # ── Company things ─────────────────────────────────────────────────────
    def list_assets(self, tid: str, cid: str, employee_id: Optional[str] = None) -> List[Dict[str, Any]]:
        names = {e["id"]: e["full_name"] for e in self._rows("hrms_employees", tid, company_id=cid)}
        since = {m["asset_id"]: m["issued_on"] for m in self._rows("hrms_asset_moves", tid, company_id=cid) if not m["returned_on"]}
        return [{**{k: a[k] for k in ("id", "asset_no", "name", "category", "serial_no", "bought_on", "status", "employee_id", "note")}, "value": float(a["value"]), "holder": names.get(a["employee_id"], ""), "since": since.get(a["id"])}
                for a in self._rows("hrms_assets", tid, "asset_no", company_id=cid, **({"employee_id": employee_id} if employee_id else {}))]

    def save_asset(self, tid: str, cid: str, data: Dict[str, Any], actor: str, asset_id: Optional[str] = None) -> Dict[str, Any]:
        required(data, name="Name", category="Type")
        values = {"name": text(data["name"]), "category": choice(data["category"], "Type", ASSET_KINDS), "serial_no": text(data.get("serial_no")), "bought_on": optional_date(data.get("bought_on"), "Bought on"),
                  "value": number(data.get("value") or 0, "Value"), "note": text(data.get("note"))}
        with self.db.transaction(tid):
            if asset_id:
                self._get("hrms_assets", tid, asset_id, "Item", cid)
                self._update("hrms_assets", tid, asset_id, values)
            else:
                asset_id = new_id("ast")
                self._insert("hrms_assets", {"id": asset_id, "tenant_id": tid, "company_id": cid, "asset_no": self.numbering.next_number(tid, cid, "ASSET", prefix="AST-"), **values, "created_at": utc_now_iso()})
            self._log(tid, actor, "asset.saved", "hrms_asset", asset_id, {"name": values["name"]})
        return {"id": asset_id}

    def move_asset(self, tid: str, cid: str, asset_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Give an item to someone, take it back, or put it aside."""
        action = choice(data.get("action"), "Action", ("give", "take_back", "repair", "retire", "available"))
        with self.db.transaction(tid):
            self.db.lock_row("hrms_assets", tid, asset_id)
            a = self._get("hrms_assets", tid, asset_id, "Item", cid)
            day = iso_date(data.get("date") or self.today(tid, cid), "Date")
            if (a["status"] == "issued") != (action == "take_back"):
                raise ValueError("Take the item back first" if a["status"] == "issued" else "Nobody has this item")
            if action == "give":
                if a["status"] != "available":
                    raise ValueError("This item is not available")
                e = self._employee(tid, data.get("employee_id"), cid)
                if e["status"] != "active":
                    raise ValueError(f"{e['full_name']} has left")
                self._insert("hrms_asset_moves", {"id": new_id("mov"), "tenant_id": tid, "company_id": cid, "asset_id": asset_id, "employee_id": e["id"], "issued_on": day, "issue_note": text(data.get("note")), "issued_by": actor, "created_at": utc_now_iso()})
                self._update("hrms_assets", tid, asset_id, {"status": "issued", "employee_id": e["id"]})
            else:
                if action == "take_back":
                    move = next(m for m in self._rows("hrms_asset_moves", tid, asset_id=asset_id) if not m["returned_on"])
                    if day < move["issued_on"]:
                        raise ValueError("The date is before the item was given")
                    self._update("hrms_asset_moves", tid, move["id"], {"returned_on": day, "return_note": text(data.get("note"))})
                state = {"take_back": "repair" if flag(data.get("damaged")) else "available", "repair": "repair", "retire": "retired", "available": "available"}[action]
                self._update("hrms_assets", tid, asset_id, {"status": state, "employee_id": None})
            self._log(tid, actor, f"asset.{action}", "hrms_asset", asset_id)
        return {"status": "saved"}

    def asset_history(self, tid: str, cid: str, asset_id: str) -> Dict[str, Any]:
        self._get("hrms_assets", tid, asset_id, "Item", cid)
        return {"moves": [{**{k: m[k] for k in ("issued_on", "returned_on", "issue_note", "return_note")}, "full_name": self._employee(tid, m["employee_id"])["full_name"]} for m in self._rows("hrms_asset_moves", tid, "issued_on DESC", asset_id=asset_id)]}

    def held_assets(self, tid: str, employee_id: str) -> List[Dict[str, Any]]:
        return [{"id": a["id"], "asset_no": a["asset_no"], "name": a["name"], "serial_no": a["serial_no"], "value": float(to_decimal(a["value"]))} for a in self._rows("hrms_assets", tid, "asset_no", employee_id=employee_id)]

    def employee_file(self, tid: str, cid: str, employee_id: str, own: bool = False) -> Dict[str, Any]:
        self._employee(tid, employee_id, cid)
        return {"documents": self.list_documents(tid, employee_id, own), "tasks": self.list_tasks(tid, employee_id), "assets": self.held_assets(tid, employee_id), "trainings": self.trainings_of(tid, employee_id)}
