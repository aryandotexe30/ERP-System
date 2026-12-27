from __future__ import annotations

import json
from typing import Any, Dict, List

from packages.modules.qms.calibration import CalibrationMixin
from packages.modules.qms.common import ZERO, new_id, required, text, to_decimal, today_iso

MOVES = {
    "opening": "Opening stock", "grn": "Received from supplier", "production": "Received from production", "issue": "Issued", "sale": "Sold",
    "return": "Returned", "transfer_out": "Moved out", "transfer_in": "Moved in", "adjustment": "Adjusted", "cycle_count": "Count corrected",
}


class CertificatesMixin(CalibrationMixin):
    """Certificates of analysis, and everything known about a batch."""

    def list_certificates(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = self._label(tid, self._rows("qms_certificates", tid, "created_at DESC, coa_no DESC", company_id=cid))
        return [{k: v for k, v in r.items() if k != "content"} for r in rows]

    def get_certificate(self, tid: str, cid: str, certificate_id: str) -> Dict[str, Any]:
        row = self._get("qms_certificates", tid, certificate_id, "Certificate", cid)
        return {**row, "content": json.loads(row["content"])}

    def issue_certificate(self, tid: str, cid: str, inspection_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Certify an accepted lot. The certificate keeps its own copy of the results."""
        with self.db.transaction(tid):
            insp = self.get_inspection(tid, cid, inspection_id)
            if insp["status"] not in ("passed", "partial"):
                raise ValueError(f"{insp['insp_no']} is {insp['status']}. Only accepted units can be certified")
            if not insp["checks"]:
                raise ValueError("This inspection has no recorded checks to certify")
            if any(c["result"] != "pass" for c in insp["checks"]):
                raise ValueError("A check failed on this lot. Inspect the accepted units again and certify that inspection")
            if insp["batch_no"] and any(n["status"] != "closed" for n in self._rows("qms_ncrs", tid, item_id=insp["item_id"], batch_no=insp["batch_no"], batch_blocked=1)):
                raise ValueError(f"Batch {insp['batch_no']} is blocked by an open non-conformance report")
            company = self.services["tenancy"].get_company(tid, cid) or {}
            certificate_id, number = new_id("coa"), self.numbering.next_number(tid, cid, "COA")
            sold = insp["party_type"] == "customer"  # a receipt or work order number means nothing to the customer
            customer = text(data.get("customer_name")) or (insp["party_name"] if sold else "")
            content = {
                "coa_no": number, "issued_on": today_iso(), "company": company.get("name", ""), "customer": customer, "reference": text(data.get("reference")) or (insp["ref_no"] if sold else ""),
                "sku": insp["sku"], "item_name": insp["item_name"], "uom": insp["uom"], "batch_no": insp["batch_no"] or "", "serial_nos": insp["serial_nos"] if insp["status"] == "passed" else [],
                "qty": insp["qty_accepted"], "insp_no": insp["insp_no"], "inspected_at": insp["inspected_at"], "inspected_by": insp["inspected_by_name"],
                "issued_by": self._user_name(tid, actor), "notes": text(data.get("notes")),
                "checks": [{k: c[k] for k in ("name", "kind", "unit", "target", "min_value", "max_value", "method", "readings", "result")} for c in insp["checks"]],
            }
            self._insert("qms_certificates", {
                "id": certificate_id, "tenant_id": tid, "company_id": cid, "coa_no": number, "inspection_id": inspection_id, "item_id": insp["item_id"],
                "batch_no": insp["batch_no"], "customer_name": customer, "content": content, "issued_by": actor, "issued_on": today_iso(), "created_at": self.now(),
            })
            self._log(tid, actor, "certificate_issued", "qms_certificate", certificate_id, {"coa_no": number, "inspection": insp["insp_no"]})
        return self.get_certificate(tid, cid, certificate_id)

    def revoke_certificate(self, tid: str, cid: str, certificate_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "reason")
        with self.db.transaction(tid):
            row = self._get("qms_certificates", tid, certificate_id, "Certificate", cid)
            if row["status"] == "revoked":
                raise ValueError(f"{row['coa_no']} is already revoked")
            self._update("qms_certificates", tid, certificate_id, {"status": "revoked", "revoke_reason": text(data["reason"])})
            self._log(tid, actor, "certificate_revoked", "qms_certificate", certificate_id, {"reason": text(data["reason"])})
        return self.get_certificate(tid, cid, certificate_id)

    def list_batches(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Every batch that has moved, newest movement first."""
        seen: Dict[Any, Dict[str, Any]] = {}
        for entry in self.inventory.list_ledger(tid, cid, limit=1_000_000):
            if entry["batch_no"]:
                row = seen.setdefault((entry["item_id"], entry["batch_no"]), {"item_id": entry["item_id"], "batch_no": entry["batch_no"], "last_moved": entry["created_at"], "qty": ZERO})
                row["qty"] += to_decimal(entry["qty_delta"])
        return self._label(tid, [{**r, "qty": str(r["qty"])} for r in seen.values()])

    def batch_history(self, tid: str, cid: str, item_id: str, batch_no: str) -> Dict[str, Any]:
        """Stock, movements and quality records of one batch, in one timeline."""
        item = self._item(tid, cid, item_id)
        ledger = self._batch_ledger(tid, cid, item["id"], batch_no)
        where = {"company_id": cid, "item_id": item["id"], "batch_no": batch_no}
        inspections = self._rows("qms_inspections", tid, **where)
        ncrs = self._rows("qms_ncrs", tid, **where)
        complaints = self._rows("qms_complaints", tid, **where)
        certificates = self._rows("qms_certificates", tid, **where)
        if not (ledger or inspections or ncrs or complaints or certificates):
            raise KeyError(f"Nothing is recorded for batch {batch_no} of {item['sku']}")
        names = {w["id"]: w["name"] for w in self.inventory.list_warehouses(tid, cid)}
        documents = {i["ref_id"]: i["ref_no"] for i in inspections if i["ref_no"]}
        stock: Dict[str, Any] = {}
        timeline: List[Dict[str, Any]] = []

        def add(at: str, kind: str, title: str, detail: str = "", record_id: str = "") -> None:
            timeline.append({"at": at, "kind": kind, "title": title, "detail": detail, "id": record_id})

        for e in ledger:
            stock[e["warehouse_id"]] = stock.get(e["warehouse_id"], ZERO) + to_decimal(e["qty_delta"])
            if e["movement_type"] == "transfer_out":
                continue  # its transfer_in twin says where the stock went
            document = documents.get(e["ref_id"], "")
            title = f"Moved to {names.get(e['warehouse_id'], '')}" if e["movement_type"] == "transfer_in" else MOVES.get(e["movement_type"], e["movement_type"])
            add(e["created_at"], "stock", title, f"{to_decimal(e['qty_delta']).normalize():f} {item['uom']}{' · ' + document if document else ''}")
        for i in inspections:
            add(i["inspected_at"] or i["created_at"], "inspection", f"{i['insp_no']} {i['status']}", i["party_name"], i["id"])
        for n in ncrs:
            add(n["created_at"], "ncr", f"{n['ncr_no']} raised", n["defect"], n["id"])
            if n["decided_at"]:
                add(n["decided_at"], "ncr", f"{n['ncr_no']}: {n['disposition'].replace('_', ' ')}", n["disposition_note"], n["id"])
        for c in complaints:
            add(c["created_at"], "complaint", f"{c['complaint_no']} from {c['customer_name']}", c["subject"], c["id"])
        for c in certificates:
            add(c["created_at"], "certificate", f"{c['coa_no']} issued", c["customer_name"], c["id"])
        order = {"stock": 0, "inspection": 1, "ncr": 2, "complaint": 3, "certificate": 4}
        timeline.sort(key=lambda t: (t["at"], order[t["kind"]]))
        return {
            "item_id": item["id"], "sku": item["sku"], "item_name": item["name"], "uom": item["uom"], "batch_no": batch_no, "timeline": timeline,
            "stock": [{"warehouse": names.get(w, w), "qty": float(q)} for w, q in stock.items() if q],
            "suppliers": sorted({i["party_name"] for i in inspections if i["party_type"] == "vendor" and i["party_name"]}),
        }
