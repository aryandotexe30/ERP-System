from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import Request, Router


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc = services["insights"]
    base = "/api/v1/insights"

    def _key(req: Request) -> Any:
        return req.tenant_id, req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    def _span(req: Request) -> Any:
        return req.query.get("start", ""), req.query.get("end", "")

    @router.get(f"{base}/review", permission="finance.read", tags=["Insights"])
    def review(req: Request) -> Any:
        return {**svc.review(*_key(req), *_span(req), req.query.get("compare", "before")), "ai": svc.ai_state(req.tenant_id, req.require_user())}

    @router.get(f"{base}/what-if", permission="finance.read", tags=["Insights"])
    def what_if(req: Request) -> Any:
        return svc.what_if(*_key(req), *_span(req), req.query)

    @router.post(f"{base}/ask", permission="finance.read", tags=["Insights"])
    def ask(req: Request) -> Any:
        return svc.ask(*_key(req), req.require_user(), req.json_dict())

    @router.get(f"{base}/answers/{{answer_id}}", permission="finance.read", tags=["Insights"])
    def answer(req: Request) -> Any:
        return svc.answer(*_key(req), req.require_user()["id"], req.path_params["answer_id"])
