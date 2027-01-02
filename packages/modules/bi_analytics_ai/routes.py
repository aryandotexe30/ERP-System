from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.bi_analytics_ai.service import BIAnalyticsAIService


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: BIAnalyticsAIService = services["bi"]

    def _cid(req: Request) -> str:
        return req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    @router.get("/api/v1/bi/cockpit", permission="finance.read", tags=["BI & Analytics"])
    def cockpit(req: Request) -> Any:
        return svc.get_cockpit(req.tenant_id, _cid(req), req.query.get("role", "ceo"))

    @router.post("/api/v1/bi/reports/run", permission="finance.read", tags=["BI & Analytics"])
    def run_report(req: Request) -> Any:
        d = req.json_dict()
        try:
            return svc.run_report(
                req.tenant_id, _cid(req), d["dataset"],
                group_by=d.get("group_by"), metric=d.get("metric", "sum"),
                filters=d.get("filters"), export_format=d.get("export_format", "json"),
            )
        except ValueError as exc:
            raise HTTPError(400, str(exc))

    @router.post("/api/v1/bi/reports/save", permission="finance.read", tags=["BI & Analytics"])
    def save_report(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.save_report(req.tenant_id, _cid(req), d["name"], d["dataset"], d.get("group_by"), d.get("metric", "sum"), d.get("filters"), user["id"])

    @router.get("/api/v1/bi/reports", permission="finance.read", tags=["BI & Analytics"])
    def list_reports(req: Request) -> Any:
        rows = svc.db.fetchall("SELECT * FROM bi_saved_reports WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (req.tenant_id, _cid(req)))
        return {"reports": rows}

    @router.post("/api/v1/ai/ocr-invoice", permission="finance.read", tags=["AI"])
    def ocr_invoice(req: Request) -> Any:
        d = req.json_dict()
        return svc.ocr_extract_invoice(d.get("text", ""))

    @router.post("/api/v1/ai/forecast", permission="finance.read", tags=["AI"])
    def forecast(req: Request) -> Any:
        d = req.json_dict()
        if "values" in d:
            return svc.forecast_series([float(x) for x in d["values"]], int(d.get("periods", 3)))
        return svc.forecast_cash_flow(req.tenant_id, _cid(req), int(d.get("periods", 3)))

    @router.get("/api/v1/ai/anomalies", permission="finance.read", tags=["AI"])
    def anomalies(req: Request) -> Any:
        return {"anomalies": svc.detect_anomalies(req.tenant_id, _cid(req))}

    @router.post("/api/v1/ai/copilot", permission="finance.read", tags=["AI"])
    def copilot(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.copilot_query(req.tenant_id, _cid(req), d.get("question", "overview"), user["id"])
