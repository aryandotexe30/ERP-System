from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.documents.india import GST_STATES
from packages.modules.documents.service import DocumentsService

# Any one of these lets a user print the document
PRINT_PERMISSIONS = {
    "invoice": ("finance.read", "finance.ar.read", "sales.read"),
    "receipt": ("finance.read", "finance.ar.read"),
    "quotation": ("sales.read",),
    "sales_order": ("sales.read",),
    "challan": ("sales.read", "inventory.read"),
    "purchase_order": ("procurement.read",),
    "debit_note": ("procurement.read", "finance.read", "finance.ap.read"),
}


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: DocumentsService = services["documents"]
    auth = services["auth"]

    def _cid(req: Request) -> str:
        return req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    def _allowed(req: Request, permission: str) -> bool:
        user = req.require_user()
        scopes = user.get("api_key_scopes")
        return auth.has_permission(req.tenant_id, user["id"], permission) and (scopes is None or auth.scopes_allow(scopes, permission))

    @router.get("/api/v1/core/company-profile", permission="core.read", tags=["Core"])
    def get_profile(req: Request) -> Any:
        return {"profile": svc.get_profile(req.tenant_id, _cid(req)), "states": [{"code": c, "name": n} for c, n in GST_STATES.items()]}

    @router.put("/api/v1/core/company-profile", permission="core.write", tags=["Core"])
    def put_profile(req: Request) -> Any:
        return {"profile": svc.update_profile(req.tenant_id, _cid(req), req.json_dict(), req.require_user()["id"])}

    @router.get("/api/v1/documents/{doc_type}/{record_id}", tags=["Documents"])
    def printable(req: Request) -> Any:
        doc_type = req.path_params["doc_type"]
        if doc_type not in PRINT_PERMISSIONS:
            raise HTTPError(404, "Unknown document type")
        if not any(_allowed(req, p) for p in PRINT_PERMISSIONS[doc_type]):
            raise HTTPError(403, "You don't have access to this document")
        return svc.build(req.tenant_id, _cid(req), doc_type, req.path_params["record_id"])
