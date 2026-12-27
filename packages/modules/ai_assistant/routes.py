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

    # Worked out by formulas. These need no AI, so they check only the permission to see the records behind them.
    @router.get(f"{base}/buying", permission="procurement.read", tags=["Advice"])
    def buying(req: Request) -> Any:
        return svc.buying_advice(*ctx(req))

    @router.post(f"{base}/buying/request", permission="procurement.write", tags=["Advice"])
    def request_purchase(req: Request) -> Any:
        return svc.request_purchase(*ctx(req), req.json_dict())

    @router.get(f"{base}/late-payments", permission="finance.ar.read", tags=["Advice"])
    def late_payments(req: Request) -> Any:
        return svc.late_payments(*ctx(req))

    @router.get(f"{base}/late-payments/{{customer_id}}/message", permission="finance.ar.read", tags=["Advice"])
    def reminder(req: Request) -> Any:
        return svc.reminder(*ctx(req), req.path_params["customer_id"], req.query.get("language"), req.query.get("tone"))

    @router.get(f"{base}/quality", permission="qms.read", tags=["Advice"])
    def quality(req: Request) -> Any:
        return svc.quality_advice(*ctx(req))

    # Each lookup behind an answer checks the person's own permissions, and each person sees only their own questions.
    @router.get(f"{base}/questions", tags=["AI"])
    def questions(req: Request) -> Any:
        return svc.list_questions(*ctx(req))

    @router.post(f"{base}/questions", tags=["AI"])
    def ask_question(req: Request) -> Any:
        return svc.start_question(*ctx(req), req.json_dict())

    @router.get(f"{base}/questions/{{question_id}}", tags=["AI"])
    def question(req: Request) -> Any:
        return svc.get_question(*ctx(req), req.path_params["question_id"])
