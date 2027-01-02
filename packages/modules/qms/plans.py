from __future__ import annotations

from typing import Any, Dict, List, Optional

from packages.modules.qms.common import QualityBase, choice, new_id, number, present, required, text

GATES = ("incoming", "in_process", "final", "pre_dispatch")
SAMPLE_METHODS = ("all", "percent", "fixed")
CHECK_COLUMNS = ("seq", "name", "kind", "unit", "target", "min_value", "max_value", "method", "is_critical")


class PlansMixin(QualityBase):
    """Inspection templates: what to check, on which items, at which gate."""

    def list_templates(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = self._label(tid, self._rows("qms_templates", tid, "status, gate, code", company_id=cid))
        for row in rows:
            row["checks"] = self._template_checks(tid, row["id"])
        return rows

    def get_template(self, tid: str, cid: str, template_id: str) -> Dict[str, Any]:
        row = self._label(tid, [self._get("qms_templates", tid, template_id, "Template", cid)])[0]
        return {**row, "checks": self._template_checks(tid, template_id)}

    def create_template(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "code", "name", "gate", "checks")
        code = text(data["code"]).upper()
        with self.db.transaction(tid):
            if self._rows("qms_templates", tid, company_id=cid, code=code):
                raise ValueError(f"Template {code} already exists")
            template_id, now = new_id("qtp"), self.now()
            self._insert("qms_templates", {
                "id": template_id, "tenant_id": tid, "company_id": cid, "code": code, **self._template_values(tid, cid, data),
                "created_by": actor, "created_at": now, "updated_at": now,
            })
            self._write_checks(tid, template_id, data["checks"])
            self._log(tid, actor, "template_created", "qms_template", template_id, {"code": code})
        return self.get_template(tid, cid, template_id)

    def update_template(self, tid: str, cid: str, template_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Replace the template's content as a new version. Inspections keep the checks they were created with."""
        required(data, "name", "gate", "checks")
        with self.db.transaction(tid):
            old = self._get("qms_templates", tid, template_id, "Template", cid)
            version = old["version"] + 1
            self._update("qms_templates", tid, template_id, {**self._template_values(tid, cid, data), "version": version, "updated_at": self.now()})
            self.db.execute("DELETE FROM qms_template_checks WHERE tenant_id = ? AND template_id = ?", (tid, template_id))
            self._write_checks(tid, template_id, data["checks"])
            self._log(tid, actor, "template_updated", "qms_template", template_id, {"version": version, "checks": data["checks"]})
        return self.get_template(tid, cid, template_id)

    def set_template_status(self, tid: str, cid: str, template_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        status = choice(data.get("status"), "status", ("active", "retired"))
        with self.db.transaction(tid):
            self._get("qms_templates", tid, template_id, "Template", cid)
            self._update("qms_templates", tid, template_id, {"status": status, "updated_at": self.now()})
            self._log(tid, actor, f"template_{status}", "qms_template", template_id)
        return self.get_template(tid, cid, template_id)

    def _template_values(self, tid: str, cid: str, data: Dict[str, Any]) -> Dict[str, Any]:
        gate = choice(data.get("gate"), "gate", GATES)
        method = choice(data.get("sample_method") or "all", "sample_method", SAMPLE_METHODS)
        value = number(data.get("sample_value") or 0, "Sample size", exclusive=method != "all")
        if method == "percent" and value > 100:
            raise ValueError("Sample size cannot be more than 100 percent")
        return {
            "name": text(data["name"]), "gate": gate,
            "item_id": self._item(tid, cid, data["item_id"])["id"] if data.get("item_id") else None,
            "category": "" if data.get("item_id") else text(data.get("category")),
            "operation": text(data.get("operation")) if gate == "in_process" else "",
            "hold_stock": bool(data.get("hold_stock", True)) and gate in ("incoming", "final"),
            "sample_method": method, "sample_value": value, "notes": text(data.get("notes")),
        }

    def _write_checks(self, tid: str, template_id: str, checks: List[Dict[str, Any]]) -> None:
        for seq, check in enumerate(checks, start=1):
            required(check, "name")
            name = text(check["name"])
            kind = choice(check.get("kind") or "pass_fail", "kind", ("numeric", "pass_fail"))
            limits: Dict[str, Any] = {"target": None, "min_value": None, "max_value": None}
            if kind == "numeric":
                for key in limits:
                    if check.get(key) not in (None, ""):
                        limits[key] = number(check[key], f"{name}: {key.replace('_value', '')}", None)
                low, high, target = limits["min_value"], limits["max_value"], limits["target"]
                if low is None and high is None:
                    raise ValueError(f"{name}: enter a minimum, a maximum or both")
                if low is not None and high is not None and low > high:
                    raise ValueError(f"{name}: the minimum is above the maximum")
                if target is not None and ((low is not None and target < low) or (high is not None and target > high)):
                    raise ValueError(f"{name}: the target is outside its own limits")
            self._insert("qms_template_checks", {
                "id": new_id("qtc"), "tenant_id": tid, "template_id": template_id, "seq": seq, "name": name, "kind": kind,
                "unit": text(check.get("unit")), **limits, "method": text(check.get("method")), "is_critical": bool(check.get("is_critical")),
            })

    def _template_checks(self, tid: str, template_id: str) -> List[Dict[str, Any]]:
        return [present(c) for c in self._rows("qms_template_checks", tid, "seq", template_id=template_id)]

    def _match_template(self, tid: str, cid: str, gate: str, item: Dict[str, Any], operation: str = "") -> Optional[Dict[str, Any]]:
        """The most specific active template: item first, then category, then one for every item."""
        best, best_score = None, -1
        for row in self._rows("qms_templates", tid, "code", company_id=cid, gate=gate, status="active"):
            if row["item_id"] not in (None, item["id"]):
                continue
            if row["category"] and row["category"].casefold() != item["category"].casefold():
                continue
            if row["operation"] and row["operation"].casefold() != operation.casefold():
                continue
            score = (4 if row["item_id"] else 2 if row["category"] else 0) + (1 if row["operation"] else 0)
            if score > best_score:
                best, best_score = row, score
        return best
