from __future__ import annotations

from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.qms.demo import load_sample_data
from packages.modules.qms.service import QualityService

BASE = "/api/v1/qms"
READ, WRITE, INSPECT, APPROVE = (f"qms.{p}" for p in ("read", "write", "inspect", "approve"))


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: QualityService = services["qms"]
    tenancy = services["tenancy"]

    def company(req: Request) -> str:
        if not req.company_id:
            return tenancy.ensure_default_company(req.tenant_id)["id"]
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return found["id"]

    def get(path: str, fn: Callable[[str, str, Request], Any]) -> None:
        router.add("GET", BASE + path, lambda req: fn(req.tenant_id, company(req), req), permission=READ, tags=["Quality"])

    def post(path: str, permission: str, fn: Callable[[str, str, Any, Dict[str, Any], str], Any], method: str = "POST") -> None:
        def handler(req: Request) -> Any:
            return fn(req.tenant_id, company(req), req.path_params.get("id"), req.json_dict(), req.require_user()["id"])
        router.add(method, BASE + path, handler, permission=permission, tags=["Quality"])

    # Setup
    post("/setup", WRITE, lambda t, c, i, d, a: svc.setup(t, c))
    post("/sample-data", WRITE, lambda t, c, i, d, a: load_sample_data(svc, t, c, a))
    get("/options", lambda t, c, r: svc.options(t, c))
    get("/summary", lambda t, c, r: svc.summary(t, c, r.query.get("from")))

    # Templates
    get("/templates", lambda t, c, r: {"templates": svc.list_templates(t, c)})
    post("/templates", WRITE, lambda t, c, i, d, a: svc.create_template(t, c, d, a))
    get("/templates/{id}", lambda t, c, r: svc.get_template(t, c, r.path_params["id"]))
    post("/templates/{id}", WRITE, svc.update_template, method="PUT")
    post("/templates/{id}/status", WRITE, svc.set_template_status)

    # Inspections
    get("/inspections", lambda t, c, r: {"inspections": svc.list_inspections(t, c, r.query.get("status"))})
    post("/inspections", INSPECT, lambda t, c, i, d, a: svc.create_inspection(t, c, d, a))
    get("/inspections/{id}", lambda t, c, r: svc.get_inspection(t, c, r.path_params["id"]))
    post("/inspections/{id}/results", INSPECT, svc.record_results)
    post("/inspections/{id}/decide", INSPECT, svc.decide_inspection)
    post("/inspections/{id}/waive", APPROVE, svc.waive_inspection)
    get("/dispatch-clearance/{id}", lambda t, c, r: svc.dispatch_clearance(t, c, r.path_params["id"]))

    # Non-conformance
    get("/ncrs", lambda t, c, r: {"ncrs": svc.list_ncrs(t, c)})
    post("/ncrs", INSPECT, lambda t, c, i, d, a: svc.create_ncr(t, c, d, a))
    get("/ncrs/{id}", lambda t, c, r: svc.get_ncr(t, c, r.path_params["id"]))
    post("/ncrs/{id}/decide", APPROVE, svc.decide_ncr)

    # Corrective and preventive action
    get("/capas", lambda t, c, r: {"capas": svc.list_capas(t, c)})
    post("/capas", INSPECT, lambda t, c, i, d, a: svc.create_capa(t, c, d, a))
    get("/capas/{id}", lambda t, c, r: svc.get_capa(t, c, r.path_params["id"]))
    post("/capas/{id}/root-cause", WRITE, svc.set_root_cause)
    post("/capas/{id}/actions", WRITE, svc.add_capa_action)
    post("/capa-actions/{id}/done", INSPECT, svc.finish_capa_action)
    post("/capas/{id}/verify", APPROVE, svc.verify_capa)

    # Complaints
    get("/complaints", lambda t, c, r: {"complaints": svc.list_complaints(t, c)})
    post("/complaints", INSPECT, lambda t, c, i, d, a: svc.create_complaint(t, c, d, a))
    get("/complaints/{id}", lambda t, c, r: svc.get_complaint(t, c, r.path_params["id"]))
    post("/complaints/{id}/ncr", INSPECT, svc.complaint_to_ncr)
    post("/complaints/{id}/resolve", WRITE, svc.resolve_complaint)

    # Measuring equipment
    get("/equipment", lambda t, c, r: {"equipment": svc.list_equipment(t, c)})
    post("/equipment", WRITE, lambda t, c, i, d, a: svc.create_equipment(t, c, d, a))
    get("/equipment/{id}", lambda t, c, r: svc.get_equipment(t, c, r.path_params["id"]))
    post("/equipment/{id}/calibrations", WRITE, svc.record_calibration)
    post("/equipment/{id}/retire", WRITE, svc.retire_equipment)

    # Certificates and batches
    get("/certificates", lambda t, c, r: {"certificates": svc.list_certificates(t, c)})
    get("/certificates/{id}", lambda t, c, r: svc.get_certificate(t, c, r.path_params["id"]))
    post("/inspections/{id}/certificate", APPROVE, svc.issue_certificate)
    post("/certificates/{id}/revoke", APPROVE, svc.revoke_certificate)
    get("/batches", lambda t, c, r: {"batches": svc.list_batches(t, c)})
    get("/batch-history", lambda t, c, r: svc.batch_history(t, c, r.query.get("item_id", ""), r.query.get("batch_no", "")))
