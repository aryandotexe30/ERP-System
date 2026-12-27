from __future__ import annotations

from typing import Any, Dict, Tuple

from packages.core.http_router import Request, Router


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc = services["ai"]
    base = "/api/v1/assistant"

    def ctx(req: Request) -> Tuple[str, str, Any]:
        """Tenant, company and the person asking. A company of another tenant is never accepted."""
        cid = req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]
        if all(c["id"] != cid for c in services["tenancy"].list_companies(req.tenant_id)):
            raise KeyError("Company not found")
        return req.tenant_id, cid, svc.actor(req.require_user())

    @router.get(f"{base}/status", tags=["AI"])
    def status(req: Request) -> Any:
        tid, _, who = ctx(req)
        return svc.status(tid, who)

    @router.get(f"{base}/settings", permission="core.admin", tags=["AI"])
    def settings(req: Request) -> Any:
        return svc.settings(req.tenant_id)

    @router.put(f"{base}/settings", permission="core.admin", tags=["AI"])
    def save_settings(req: Request) -> Any:
        tid, _, who = ctx(req)
        return svc.save_settings(tid, who, req.json_dict())

    @router.post(f"{base}/connect", permission="core.admin", tags=["AI"])
    def connect(req: Request) -> Any:
        tid, _, who = ctx(req)
        return svc.connect(tid, who, req.json_dict())

    @router.post(f"{base}/disconnect", permission="core.admin", tags=["AI"])
    def disconnect(req: Request) -> Any:
        tid, _, who = ctx(req)
        return svc.disconnect(tid, who)

    @router.get(f"{base}/research", tags=["AI"])
    def list_research(req: Request) -> Any:
        return {"research": svc.list_research(*ctx(req))}

    @router.post(f"{base}/research", tags=["AI"])
    def start_research(req: Request) -> Any:
        return svc.start_research(*ctx(req), req.json_dict())

    @router.get(f"{base}/research/{{research_id}}", tags=["AI"])
    def get_research(req: Request) -> Any:
        return svc.get_research(*ctx(req), req.path_params["research_id"])

    @router.post(f"{base}/research/{{research_id}}/save", tags=["AI"])
    def save_to_record(req: Request) -> Any:
        return svc.save_to_record(*ctx(req), req.path_params["research_id"], req.json_dict())
