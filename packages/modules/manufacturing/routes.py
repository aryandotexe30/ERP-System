from __future__ import annotations

from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.manufacturing.demo import load_sample_data
from packages.modules.manufacturing.service import ManufacturingService

BASE = "/api/v1/manufacturing"
READ, WRITE, EXECUTE, APPROVE = (f"manufacturing.{p}" for p in ("read", "write", "execute", "approve"))


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: ManufacturingService = services["manufacturing"]
    tenancy = services["tenancy"]

    def company(req: Request) -> str:
        if not req.company_id:
            return tenancy.ensure_default_company(req.tenant_id)["id"]
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return found["id"]

    def get(path: str, permission: str, fn: Callable[[str, str, Request], Any]) -> None:
        router.add("GET", BASE + path, lambda req: fn(req.tenant_id, company(req), req), permission=permission, tags=["Manufacturing"])

    def post(path: str, permission: str, fn: Callable[[str, str, Request, Dict[str, Any], str], Any], method: str = "POST") -> None:
        def handler(req: Request) -> Any:
            return fn(req.tenant_id, company(req), req, req.json_dict(), req.require_user()["id"])
        router.add(method, BASE + path, handler, permission=permission, tags=["Manufacturing"])

    # Setup
    post("/setup", WRITE, lambda t, c, r, d, a: svc.setup(t, c))
    post("/sample-data", WRITE, lambda t, c, r, d, a: load_sample_data(svc, t, c, a))

    # Work centers, machines, shifts, routings
    get("/work-centers", READ, lambda t, c, r: {"work_centers": svc.list_work_centers(t, c)})
    post("/work-centers", WRITE, lambda t, c, r, d, a: svc.create_work_center(t, c, d, a))
    post("/machines", WRITE, lambda t, c, r, d, a: svc.create_machine(t, c, d, a))
    get("/shifts", READ, lambda t, c, r: {"shifts": svc.list_shifts(t, c)})
    post("/shifts", WRITE, lambda t, c, r, d, a: svc.create_shift(t, c, d, a))
    get("/holidays", READ, lambda t, c, r: {"holidays": svc.list_holidays(t, c)})
    post("/holidays", WRITE, lambda t, c, r, d, a: svc.add_holiday(t, c, d, a))
    get("/routings", READ, lambda t, c, r: {"routings": svc.list_routings(t, c)})
    post("/routings", WRITE, lambda t, c, r, d, a: svc.create_routing(t, c, d, a))

    # BOMs and change notes
    get("/boms", READ, lambda t, c, r: {"boms": svc.list_boms(t, c)})
    post("/boms", WRITE, lambda t, c, r, d, a: svc.create_bom(t, c, d, a))
    get("/boms/{id}", READ, lambda t, c, r: svc.get_bom(t, c, r.path_params["id"]))
    post("/boms/{id}", WRITE, lambda t, c, r, d, a: svc.update_bom(t, c, r.path_params["id"], d, a), method="PUT")
    post("/boms/{id}/activate", WRITE, lambda t, c, r, d, a: svc.activate_bom(t, c, r.path_params["id"], a))
    get("/boms/{id}/explode", READ, lambda t, c, r: svc.explode_bom(t, c, r.path_params["id"], r.query.get("qty", 1)))
    get("/boms/{id}/cost", READ, lambda t, c, r: svc.cost_rollup(t, c, r.path_params["id"], r.query.get("qty")))
    get("/ecns", READ, lambda t, c, r: {"ecns": svc.list_ecns(t, c)})
    post("/ecns", WRITE, lambda t, c, r, d, a: svc.create_ecn(t, c, d, a))
    get("/ecns/{id}", READ, lambda t, c, r: svc.get_ecn(t, c, r.path_params["id"]))
    post("/ecns/{id}/submit", WRITE, lambda t, c, r, d, a: svc.submit_ecn(t, c, r.path_params["id"], a))
    post("/ecns/{id}/decide", APPROVE, lambda t, c, r, d, a: svc.decide_ecn(t, c, r.path_params["id"], d, a))
    post("/ecns/{id}/implement", WRITE, lambda t, c, r, d, a: svc.implement_ecn(t, c, r.path_params["id"], d, a))

    # Work orders
    get("/work-orders", READ, lambda t, c, r: {"work_orders": svc.list_work_orders(t, c, r.query.get("status"))})
    post("/work-orders", WRITE, lambda t, c, r, d, a: svc.create_work_order(t, c, d, a))
    get("/work-orders/{id}", READ, lambda t, c, r: svc.get_work_order(t, c, r.path_params["id"]))
    get("/work-orders/{id}/cost", READ, lambda t, c, r: svc.production_cost(t, c, r.path_params["id"]))
    post("/work-orders/{id}/release", WRITE, lambda t, c, r, d, a: svc.release_work_order(t, c, r.path_params["id"], d, a))
    post("/work-orders/{id}/issue", WRITE, lambda t, c, r, d, a: svc.issue_materials(t, c, r.path_params["id"], d, a))
    post("/work-orders/{id}/return", WRITE, lambda t, c, r, d, a: svc.return_material(t, c, r.path_params["id"], d, a))
    post("/work-orders/{id}/receive", WRITE, lambda t, c, r, d, a: svc.receive_production(t, c, r.path_params["id"], d, a))
    post("/work-orders/{id}/complete", WRITE, lambda t, c, r, d, a: svc.complete_work_order(t, c, r.path_params["id"], a))
    post("/work-orders/{id}/close", WRITE, lambda t, c, r, d, a: svc.close_work_order(t, c, r.path_params["id"], a))
    post("/work-orders/{id}/cancel", WRITE, lambda t, c, r, d, a: svc.cancel_work_order(t, c, r.path_params["id"], a))

    # Shop floor
    get("/kiosk/options", EXECUTE, lambda t, c, r: svc.kiosk_options(t, c))
    get("/job-cards", EXECUTE, lambda t, c, r: {"job_cards": svc.list_job_cards(t, c, r.query.get("work_center_id"))})
    post("/job-cards/{id}/start", EXECUTE, lambda t, c, r, d, a: svc.start_job_card(t, c, r.path_params["id"], d, a))
    post("/job-cards/{id}/pause", EXECUTE, lambda t, c, r, d, a: svc.pause_job_card(t, c, r.path_params["id"], a))
    post("/job-cards/{id}/report", EXECUTE, lambda t, c, r, d, a: svc.report_job_card(t, c, r.path_params["id"], d, a))
    post("/job-cards/{id}/qc", APPROVE, lambda t, c, r, d, a: svc.set_job_card_qc(t, c, r.path_params["id"], d, a))
    post("/downtime", EXECUTE, lambda t, c, r, d, a: svc.start_downtime(t, c, d, a))
    post("/downtime/{id}/end", EXECUTE, lambda t, c, r, d, a: svc.end_downtime(t, c, r.path_params["id"], a))

    # Reports
    get("/downtime", READ, lambda t, c, r: {"downtime": svc.list_downtime(t, c)})
    get("/reports/wip", READ, lambda t, c, r: svc.wip_report(t, c))
    get("/reports/efficiency", READ, lambda t, c, r: {"work_centers": svc.efficiency_report(t, c, r.query.get("from"), r.query.get("to"))})
