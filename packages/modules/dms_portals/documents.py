from __future__ import annotations

import base64
import binascii
import hashlib
import mimetypes
import re
from typing import Any, Dict, List, Optional

from packages.modules.dms_portals.common import Actor, choice, dt, iso_date, json, new_id, required, text, utc_now_iso
from packages.modules.dms_portals.extract import readable_text
from packages.modules.dms_portals.records import RecordsMixin, like_all

MAX_FILE = 15 * 1024 * 1024
FOLDERS = [
    ("sales", "Sales and customers", []), ("purchases", "Purchases and suppliers", []), ("licences", "Licences and certificates", []),
    ("designs", "Drawings and specifications", []), ("people", "People", ["HRManager"]),
]
# Where a file attached to a record is kept.
FOLDER_FOR = {"sales.": "sales", "finance.": "sales", "procurement.": "purchases", "inventory.": "designs", "manufacturing.": "designs", "qms.": "licences", "hrms.": "people"}
# Records so personal that their files stay hidden from everyone without this permission, wherever they are kept.
PRIVATE = ("hrms.",)


def decode_file(data: Dict[str, Any], limit: int = MAX_FILE) -> Dict[str, Any]:
    """Read { filename, content_base64 } from a request."""
    required(data, filename="A file", content_base64="A file")
    encoded = str(data["content_base64"])
    if len(encoded) > limit * 4 // 3 + 8:
        raise ValueError(f"The file is larger than {limit // 1024 // 1024} MB")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The file did not arrive whole. Try again") from None
    if not raw:
        raise ValueError("The file is empty")
    if len(raw) > limit:
        raise ValueError(f"The file is larger than {limit // 1024 // 1024} MB")
    name = re.sub(r"[\x00-\x1f\x7f/\\:*?\"<>|\u202a-\u202e\u2066-\u2069]", "_", text(data["filename"]))[-120:] or "file"
    return {"filename": name, "raw": raw, "content_type": mimetypes.guess_type(name)[0] or "application/octet-stream"}


class DocumentsMixin(RecordsMixin):
    """Folders, documents with versions and tags, search, and links to records."""

    # ── Folders ────────────────────────────────────────────────────────────
    def _folders(self, tid: str, cid: str) -> Dict[str, Dict[str, Any]]:
        rows = self._rows("dms_folders", tid, "name", company_id=cid)
        if not rows:
            with self.db.transaction(tid):
                self.db.lock_row("core_tenants", tid, tid)
                rows = self._rows("dms_folders", tid, "name", company_id=cid)
                if not rows:
                    for key, name, roles in FOLDERS:
                        self._insert("dms_folders", {"id": new_id("fld"), "tenant_id": tid, "company_id": cid, "name": name, "system_key": key,
                                                     "roles_json": roles, "created_by": "system", "created_at": utc_now_iso()})
                    rows = self._rows("dms_folders", tid, "name", company_id=cid)
        for row in rows:
            row["roles"] = json.loads(row.pop("roles_json"))
        return {r["id"]: r for r in rows}

    @staticmethod
    def _open_to(who: Actor, folders: Dict[str, Dict[str, Any]], folder_id: Optional[str]) -> bool:
        """A folder is open when it and every folder above it are."""
        if who.is_owner:
            return True
        while folder_id:
            folder = folders.get(folder_id)
            if not folder or (folder["roles"] and not who.roles & set(folder["roles"])):
                return False
            folder_id = folder["parent_id"]
        return True

    def list_folders(self, tid: str, cid: str, who: Actor) -> List[Dict[str, Any]]:
        folders = self._folders(tid, cid)
        counts = {r["folder_id"]: int(r["c"]) for r in self.db.fetchall(
            "SELECT folder_id, COUNT(*) AS c FROM dms_documents WHERE tenant_id = ? AND company_id = ? AND status = 'active' GROUP BY folder_id", (tid, cid))}
        return [{"id": f["id"], "parent_id": f["parent_id"], "name": f["name"], "roles": f["roles"], "documents": counts.get(f["id"], 0)}
                for f in folders.values() if self._open_to(who, folders, f["id"])]

    def _folder(self, tid: str, cid: str, who: Actor, folder_id: Any) -> Dict[str, Any]:
        folders = self._folders(tid, cid)
        folder = folders.get(text(folder_id))
        if not folder or not self._open_to(who, folders, folder["id"]):
            raise KeyError("Folder not found")
        return folder

    def _folder_name(self, tid: str, cid: str, data: Dict[str, Any], parent_id: Optional[str], own_id: str = "") -> str:
        required(data, name="A folder name")
        name = text(data["name"], 80)
        if any(f["name"].lower() == name.lower() and f["parent_id"] == parent_id and f["id"] != own_id for f in self._folders(tid, cid).values()):
            raise ValueError(f"There is already a folder called {name} here")
        return name

    def _folder_roles(self, tid: str, who: Actor, data: Dict[str, Any]) -> List[str]:
        roles = data.get("roles") or []
        if roles:
            who.need("dms.admin")
            known = {r["name"] for r in self.auth.list_roles(tid)}
            if not isinstance(roles, list) or any(r not in known for r in roles):
                raise ValueError("Choose roles from the list")
            if not who.is_owner and not who.roles & set(roles):
                raise ValueError("Include one of your own roles, or you would lose the folder yourself")
        return roles

    def create_folder(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        with self.db.transaction(tid):
            parent = self._folder(tid, cid, who, data["parent_id"])["id"] if data.get("parent_id") else None
            row = {"id": new_id("fld"), "tenant_id": tid, "company_id": cid, "parent_id": parent, "name": self._folder_name(tid, cid, data, parent),
                   "roles_json": self._folder_roles(tid, who, data), "created_by": who.id, "created_at": utc_now_iso()}
            self._insert("dms_folders", row)
            self._log(tid, who.id, "folder_created", "dms_folder", row["id"], {"name": row["name"]})
        return {"id": row["id"], "name": row["name"]}

    def update_folder(self, tid: str, cid: str, who: Actor, folder_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        who.need("dms.admin")
        with self.db.transaction(tid):
            folder = self._folder(tid, cid, who, folder_id)
            values = {"name": self._folder_name(tid, cid, data, folder["parent_id"], folder["id"]), "roles_json": self._folder_roles(tid, who, data)}
            self._update("dms_folders", tid, folder["id"], values)
            self._log(tid, who.id, "folder_changed", "dms_folder", folder["id"], values)
        return {"id": folder["id"], "name": values["name"]}

    def delete_folder(self, tid: str, cid: str, who: Actor, folder_id: str) -> Dict[str, Any]:
        who.need("dms.admin")
        with self.db.transaction(tid):
            folder = self._folder(tid, cid, who, folder_id)
            if self._rows("dms_documents", tid, folder_id=folder["id"]) or self._rows("dms_folders", tid, parent_id=folder["id"]):
                raise ValueError("Move everything out of this folder first, archived documents too")
            if len(self._folders(tid, cid)) == 1:
                raise ValueError("Keep at least one folder")
            self.db.execute("DELETE FROM dms_folders WHERE tenant_id = ? AND id = ?", (tid, folder["id"]))
            self._log(tid, who.id, "folder_deleted", "dms_folder", folder["id"], {"name": folder["name"]})
        return {"deleted": True}

    # ── Who may open a document ────────────────────────────────────────────
    def _links(self, tid: str, document_id: str) -> List[Dict[str, Any]]:
        return self._rows("dms_links", tid, "created_at", document_id=document_id)

    def _may_read(self, who: Actor, folders: Dict[str, Dict[str, Any]], doc: Dict[str, Any], links: List[Dict[str, Any]]) -> bool:
        if not self._open_to(who, folders, doc["folder_id"]):
            return False
        # A link to a kind of record that is no longer known counts as private.
        needs = [self._types[l["entity_type"]].permission if l["entity_type"] in self._types else "core.admin" for l in links]
        if any(p.startswith(PRIVATE) or p == "core.admin" for p in needs) and not all(who.can(p) for p in needs if p.startswith(PRIVATE) or p == "core.admin"):
            return False
        # Staff without the document library still see what is attached to records they work on.
        return who.can("dms.read") or any(who.can(p) for p in needs)

    def _document(self, tid: str, cid: str, who: Actor, document_id: Any) -> Dict[str, Any]:
        doc = self._row("dms_documents", tid, company_id=cid, id=text(document_id))
        if not doc or not self._may_read(who, self._folders(tid, cid), doc, self._links(tid, doc["id"])):
            raise KeyError("Document not found")
        return doc

    def _may_write(self, tid: str, who: Actor, doc: Dict[str, Any]) -> bool:
        return who.can("dms.write") or doc["created_by"] == who.id

    def _writable(self, tid: str, cid: str, who: Actor, document_id: Any) -> Dict[str, Any]:
        doc = self._document(tid, cid, who, document_id)
        if not self._may_write(tid, who, doc):
            raise PermissionError("Only the person who added this document, or someone who manages documents, can change it")
        return doc

    # ── Reading ────────────────────────────────────────────────────────────
    def _present(self, tid: str, docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        names, soon = self._names(tid), (dt.date.today() + dt.timedelta(days=30)).isoformat()
        out = []
        for d in docs:
            v = self._row("dms_document_versions", tid, document_id=d["id"], version=d["current_version"]) or {}
            out.append({
                **{k: d[k] for k in ("id", "folder_id", "title", "description", "current_version", "expiry_date", "status", "created_at", "updated_at")},
                "filename": v.get("filename", ""), "size": v.get("size", 0), "content_type": v.get("content_type", ""),
                "tags": [t["tag"] for t in self._rows("dms_tags", tid, "tag", document_id=d["id"])],
                "added_by": names.get(d["created_by"], "Portal" if d["created_by"].startswith("portal:") else ""),
                "expiry_state": "" if not d["expiry_date"] else "expired" if d["expiry_date"] < dt.date.today().isoformat() else "expiring" if d["expiry_date"] <= soon else "",
            })
        return out

    def list_documents(self, tid: str, cid: str, who: Actor, folder_id: str = "", query: str = "", tag: str = "", status: str = "active", expiring: bool = False) -> List[Dict[str, Any]]:
        choice(status, "Status", ("active", "archived"))
        clause, params = like_all(["search_text"], query)
        if folder_id:
            clause, params = clause + " AND folder_id = ?", params + [folder_id]
        if tag:
            clause += " AND id IN (SELECT document_id FROM dms_tags WHERE tenant_id = ? AND tag = ?)"
            params += [tid, tag.lower()]
        if expiring:
            clause, params = clause + " AND expiry_date IS NOT NULL AND expiry_date <= ?", params + [(dt.date.today() + dt.timedelta(days=30)).isoformat()]
        rows = self.db.fetchall(f"SELECT * FROM dms_documents WHERE tenant_id = ? AND company_id = ? AND status = ?{clause} ORDER BY updated_at DESC, id LIMIT 500", [tid, cid, status, *params])
        folders = self._folders(tid, cid)
        links: Dict[str, List[Dict[str, Any]]] = {}
        for link in self._rows("dms_links", tid):
            links.setdefault(link["document_id"], []).append(link)
        rows = [r for r in rows if self._may_read(who, folders, r, links.get(r["id"], []))][:200]
        out = self._present(tid, rows)
        words = text(query).lower().split()
        for shown, row in zip(out, rows):
            shown["folder"] = folders[row["folder_id"]]["name"]
            shown["found"] = self._snippet(tid, row, words) if words else ""
        return out

    def _snippet(self, tid: str, doc: Dict[str, Any], words: List[str]) -> str:
        """The words around the first match inside the file, when the title alone does not explain the hit."""
        if all(w in doc["title"].lower() for w in words):
            return ""
        body = (self._row("dms_document_versions", tid, document_id=doc["id"], version=doc["current_version"]) or {}).get("text_content", "")
        at = min((i for i in (body.lower().find(w) for w in words) if i >= 0), default=-1)
        return "" if at < 0 else ("…" if at > 40 else "") + body[max(0, at - 40):at + 90].strip() + "…"

    def get_document(self, tid: str, cid: str, who: Actor, document_id: str) -> Dict[str, Any]:
        doc = self._document(tid, cid, who, document_id)
        names = self._names(tid)
        seen = [self._seen_record(tid, cid, who, l["entity_type"], l["entity_id"]) for l in self._links(tid, doc["id"])]
        shares = []
        if who.can("dms.portal"):
            for s in self._rows("dms_shares", tid, "shared_at", document_id=doc["id"]):
                party = self._parties(tid, cid, s["party_kind"]).get(s["party_id"], {})
                shares.append({"party_kind": s["party_kind"], "party_id": s["party_id"], "name": party.get("name", "Removed"), "shared_at": s["shared_at"]})
        return {
            **self._present(tid, [doc])[0],
            "folder": self._folders(tid, cid)[doc["folder_id"]]["name"],
            "can_edit": self._may_write(tid, who, doc),
            "searchable": bool((self._row("dms_document_versions", tid, document_id=doc["id"], version=doc["current_version"]) or {}).get("text_content")),
            "versions": [{k: v[k] for k in ("version", "filename", "size", "note", "created_at")} | {"added_by": names.get(v["created_by"], "Portal")}
                         for v in self._rows("dms_document_versions", tid, "version DESC", document_id=doc["id"])],
            "records": [r for r in seen if r],
            "shares": shares,
        }

    def read_file(self, tid: str, cid: str, who: Actor, document_id: str, version: Any = None) -> Dict[str, Any]:
        doc = self._document(tid, cid, who, document_id)
        result = self._file(tid, doc, version)
        self._log(tid, who.id, "document_opened", "dms_document", doc["id"], {"version": result["version"]})
        return result

    def _file(self, tid: str, doc: Dict[str, Any], version: Any = None) -> Dict[str, Any]:
        try:
            wanted = int(version or doc["current_version"])
        except (TypeError, ValueError):
            raise ValueError("Version must be a number") from None
        row = self._row("dms_document_versions", tid, document_id=doc["id"], version=wanted)
        if not row:
            raise KeyError("Version not found")
        try:
            raw = self.storage.get(tid, row["storage_key"])
        except OSError:
            raise KeyError("The file is missing from storage. Restore it from a backup") from None
        return {"filename": row["filename"], "content_type": row["content_type"], "version": row["version"], "content_base64": base64.b64encode(raw).decode("ascii")}

    # ── Writing ────────────────────────────────────────────────────────────
    def add_document(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        """Add a file to a folder, or attach it to a record with entity_type and entity_id."""
        record = self.record(tid, cid, who, data.get("entity_type"), data.get("entity_id")) if data.get("entity_type") else None
        if not record:
            who.need("dms.write")
        if data.get("folder_id"):
            folder_id = self._folder(tid, cid, who, data["folder_id"])["id"]
        elif record:
            folder_id = self._folder_for(tid, cid, record["type"])
        else:
            raise ValueError("Choose a folder")
        with self.db.transaction(tid):
            doc_id = self._store_document(tid, cid, who.id, folder_id, decode_file(data), data)
            if record:
                self._link(tid, who.id, doc_id, record)
        return self.get_document(tid, cid, who, doc_id)

    def _folder_for(self, tid: str, cid: str, record_type: str) -> str:
        permission = self._types[record_type].permission
        return self._system_folder(tid, cid, next((k for p, k in FOLDER_FOR.items() if permission.startswith(p)), "designs"))

    def _system_folder(self, tid: str, cid: str, key: str) -> str:
        folders = self._folders(tid, cid)
        found = next((f for f in folders.values() if f["system_key"] == key), None)
        if not found:  # it was deleted: bring it back with its usual access
            _, name, roles = next(f for f in FOLDERS if f[0] == key)
            found = {"id": new_id("fld"), "tenant_id": tid, "company_id": cid, "name": name, "system_key": key, "roles_json": roles, "created_by": "system", "created_at": utc_now_iso()}
            self._insert("dms_folders", found)
        return found["id"]

    def _store_document(self, tid: str, cid: str, actor: str, folder_id: str, file: Dict[str, Any], data: Dict[str, Any], read_text: bool = True) -> str:
        doc_id, now = new_id("doc"), utc_now_iso()
        self._insert("dms_documents", {
            "id": doc_id, "tenant_id": tid, "company_id": cid, "folder_id": folder_id, "title": text(data.get("title"), 200) or file["filename"].rsplit(".", 1)[0],
            "description": text(data.get("description"), 2000), "expiry_date": iso_date(data["expiry_date"], "Valid until") if data.get("expiry_date") else None,
            "created_by": actor, "created_at": now, "updated_at": now,
        })
        self._set_tags(tid, doc_id, data.get("tags"))
        self._store_version(tid, actor, doc_id, 1, file, text(data.get("note"), 500), read_text)
        self._log(tid, actor, "document_added", "dms_document", doc_id, {"filename": file["filename"]})
        return doc_id

    def _store_version(self, tid: str, actor: str, doc_id: str, version: int, file: Dict[str, Any], note: str, read_text: bool) -> None:
        # The key holds no part of the file name, so a name can never choose where a file is written.
        key = f"dms/{doc_id}/{version}-{new_id()}"
        self._insert("dms_document_versions", {
            "id": new_id("ver"), "tenant_id": tid, "document_id": doc_id, "version": version, "filename": file["filename"], "content_type": file["content_type"],
            "size": len(file["raw"]), "sha256": hashlib.sha256(file["raw"]).hexdigest(), "storage_key": key, "note": note,
            "text_content": readable_text(file["raw"], file["filename"], file["content_type"]) if read_text else "", "created_by": actor, "created_at": utc_now_iso(),
        })
        self._reindex(tid, doc_id)
        self.storage.put(tid, key, file["raw"], file["content_type"])

    def _set_tags(self, tid: str, doc_id: str, tags: Any) -> None:
        parts = tags.split(",") if isinstance(tags, str) else tags if isinstance(tags, list) else []
        self.db.execute("DELETE FROM dms_tags WHERE tenant_id = ? AND document_id = ?", (tid, doc_id))
        for tag in sorted({text(t, 40).lower() for t in parts if text(t)})[:20]:
            self._insert("dms_tags", {"tenant_id": tid, "document_id": doc_id, "tag": tag})

    def _reindex(self, tid: str, doc_id: str) -> None:
        doc = self._row("dms_documents", tid, id=doc_id) or {}
        ver = self.db.fetchone("SELECT filename, text_content FROM dms_document_versions WHERE tenant_id = ? AND document_id = ? ORDER BY version DESC LIMIT 1", (tid, doc_id)) or {}
        tags = " ".join(t["tag"] for t in self._rows("dms_tags", tid, document_id=doc_id))
        words = " ".join([doc["title"], doc["description"], tags, ver.get("filename", ""), ver.get("text_content", "")]).lower()
        self._update("dms_documents", tid, doc_id, {"search_text": words})

    def add_version(self, tid: str, cid: str, who: Actor, document_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        file = decode_file(data)
        with self.db.transaction(tid):
            self.db.lock_row("dms_documents", tid, text(document_id))
            doc = self._writable(tid, cid, who, document_id)
            latest = self._rows("dms_document_versions", tid, "version DESC", document_id=doc["id"])[0]
            if latest["sha256"] == hashlib.sha256(file["raw"]).hexdigest():
                raise ValueError("This is the same file as the current version")
            version = int(latest["version"]) + 1
            self._store_version(tid, who.id, doc["id"], version, file, text(data.get("note"), 500), True)
            self._update("dms_documents", tid, doc["id"], {"current_version": version, "updated_at": utc_now_iso()})
            self._log(tid, who.id, "version_added", "dms_document", doc["id"], {"version": version, "filename": file["filename"]})
        return self.get_document(tid, cid, who, document_id)

    def update_document(self, tid: str, cid: str, who: Actor, document_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        required(data, title="A title")
        with self.db.transaction(tid):
            doc = self._writable(tid, cid, who, document_id)
            folder = self._folder(tid, cid, who, data["folder_id"])["id"] if data.get("folder_id") else doc["folder_id"]
            values = {"title": text(data["title"], 200), "description": text(data.get("description"), 2000), "folder_id": folder,
                      "expiry_date": iso_date(data["expiry_date"], "Valid until") if data.get("expiry_date") else None}
            self._update("dms_documents", tid, doc["id"], {**values, "updated_at": utc_now_iso()})
            self._set_tags(tid, doc["id"], data.get("tags"))
            self._reindex(tid, doc["id"])
            self._log(tid, who.id, "document_changed", "dms_document", doc["id"], values)
        return self.get_document(tid, cid, who, document_id)

    def set_document_status(self, tid: str, cid: str, who: Actor, document_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Archive or restore. Files are never destroyed from the screens."""
        status = choice(data.get("status"), "Status", ("active", "archived"))
        with self.db.transaction(tid):
            doc = self._writable(tid, cid, who, document_id)
            self._update("dms_documents", tid, doc["id"], {"status": status, "updated_at": utc_now_iso()})
            self._log(tid, who.id, f"document_{status}", "dms_document", doc["id"])
        return {"id": doc["id"], "status": status}

    # ── Links to records ───────────────────────────────────────────────────
    def _link(self, tid: str, actor: str, doc_id: str, record: Dict[str, Any]) -> None:
        if not self._row("dms_links", tid, document_id=doc_id, entity_type=record["type"], entity_id=record["id"]):
            self._insert("dms_links", {"tenant_id": tid, "document_id": doc_id, "entity_type": record["type"], "entity_id": record["id"], "created_by": actor, "created_at": utc_now_iso()})
            self._log(tid, actor, "document_linked", "dms_document", doc_id, {"record": record["number"]})

    def link_document(self, tid: str, cid: str, who: Actor, document_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        with self.db.transaction(tid):
            doc = self._writable(tid, cid, who, document_id)
            self._link(tid, who.id, doc["id"], self.record(tid, cid, who, data.get("entity_type"), data.get("entity_id")))
        return self.get_document(tid, cid, who, document_id)

    def unlink_document(self, tid: str, cid: str, who: Actor, document_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        with self.db.transaction(tid):
            doc = self._writable(tid, cid, who, document_id)
            record = self.record(tid, cid, who, data.get("entity_type"), data.get("entity_id"))
            self.db.execute("DELETE FROM dms_links WHERE tenant_id = ? AND document_id = ? AND entity_type = ? AND entity_id = ?", (tid, doc["id"], record["type"], record["id"]))
            self._log(tid, who.id, "document_unlinked", "dms_document", doc["id"], {"record": record["number"]})
        return {"unlinked": True}

    def record_documents(self, tid: str, cid: str, who: Actor, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        folders, docs = self._folders(tid, cid), []
        for link in self._rows("dms_links", tid, "created_at DESC", entity_type=record["type"], entity_id=record["id"]):
            doc = self._row("dms_documents", tid, company_id=cid, id=link["document_id"], status="active")
            if doc and self._may_read(who, folders, doc, self._links(tid, doc["id"])):
                docs.append(doc)
        return self._present(tid, docs)

    # ── Sharing outside the company ────────────────────────────────────────
    def share_document(self, tid: str, cid: str, who: Actor, document_id: str, data: Dict[str, Any], on: bool = True) -> Dict[str, Any]:
        who.need("dms.portal")
        kind = choice(data.get("party_kind"), "Share with", ("customer", "supplier"))
        party_id = text(data.get("party_id"))
        with self.db.transaction(tid):
            doc = self._document(tid, cid, who, document_id)
            if on:
                party = self._parties(tid, cid, kind).get(party_id)
                if not party:
                    raise KeyError(f"{kind.capitalize()} not found")
                if any(self._types[l["entity_type"]].permission.startswith(PRIVATE) for l in self._links(tid, doc["id"]) if l["entity_type"] in self._types):
                    raise ValueError("This document belongs to an employee's record, so it can't be shared outside")
                if not self._row("dms_shares", tid, document_id=doc["id"], party_kind=kind, party_id=party_id):
                    self._insert("dms_shares", {"tenant_id": tid, "company_id": cid, "document_id": doc["id"], "party_kind": kind, "party_id": party_id, "shared_by": who.id, "shared_at": utc_now_iso()})
            else:
                self.db.execute("DELETE FROM dms_shares WHERE tenant_id = ? AND document_id = ? AND party_kind = ? AND party_id = ?", (tid, doc["id"], kind, party_id))
            self._log(tid, who.id, "document_shared" if on else "document_unshared", "dms_document", doc["id"], {"party_kind": kind, "party_id": party_id})
        return {"shared": on}
