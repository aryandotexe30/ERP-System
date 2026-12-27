from __future__ import annotations

from typing import Any, Dict

from packages.modules.manufacturing.engineering import EngineeringMixin
from packages.modules.manufacturing.production import ProductionMixin


class ManufacturingService(EngineeringMixin, ProductionMixin):
    """Manufacturing & Production (MRP / MES)."""

    def setup(self, tid: str, cid: str) -> Dict[str, Any]:
        """Create the ledger accounts and roles this module needs. Safe to repeat."""
        with self.db.transaction(tid):
            self.ensure_accounts(tid, cid)
            return {"roles_created": self.ensure_roles(tid)}
