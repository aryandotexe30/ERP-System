from __future__ import annotations

from typing import Any, Dict

from packages.modules.dms_portals.mail_account import MailAccountMixin
from packages.modules.dms_portals.portal_staff import PortalStaffMixin


class DocumentsPortalsService(MailAccountMixin, PortalStaffMixin):
    """Documents, comments, notices, the company's email account, and the customer and supplier portals."""

    def __init__(self, services: Dict[str, Any]) -> None:
        super().__init__(services)
        self.mail_readers = []
