from __future__ import annotations

from typing import Any, Dict, List

from packages.modules.qms.common import QMS_ROLES
from packages.modules.qms.nonconformance import NonConformanceMixin


class QualityService(NonConformanceMixin):
    """Quality Management (QMS)."""

    def setup(self, tid: str, cid: str) -> Dict[str, Any]:
        """Create the roles this module needs. Safe to repeat."""
        with self.db.transaction(tid):
            existing = {r["name"] for r in self.auth.list_roles(tid)}
            created: List[str] = [name for name in QMS_ROLES if name not in existing]
            for name in created:
                self.auth.create_role(tid, name, QMS_ROLES[name], "Created by Quality")
            return {"roles_created": created}

    def options(self, tid: str, cid: str) -> Dict[str, Any]:
        """Choices for the forms, without costs or balances, so inspectors need no inventory rights."""
        pick = lambda rows, *keys: [{k: r[k] for k in ("id", *keys)} for r in rows]  # noqa: E731
        return {
            "items": pick(self.inventory.list_items(tid, cid), "sku", "name", "uom", "category", "track_batch", "track_serial"),
            "warehouses": pick(self.inventory.list_warehouses(tid, cid), "code", "name", "warehouse_type"),
            "vendors": pick(self._parties(tid, cid, "vendor"), "name"),
            "customers": pick(self._parties(tid, cid, "customer"), "name"),
        }
