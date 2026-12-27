from __future__ import annotations

from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.fleet.demo import load_sample_data
from packages.modules.fleet.service import FleetService

BASE = "/api/v1/fleet"
READ, WRITE, APPROVE, DRIVE = (f"fleet.{p}" for p in ("read", "write", "approve", "drive"))


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: FleetService = services["fleet"]
    tenancy, auth = services["tenancy"], services["auth"]

    def company(req: Request) -> str:
        if not req.company_id:
            return tenancy.ensure_default_company(req.tenant_id)["id"]
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return found["id"]

    def get(path: str, fn: Callable[[str, str, Request], Any], permission: str = READ) -> None:
        router.add("GET", BASE + path, lambda req: fn(req.tenant_id, company(req), req), permission=permission, tags=["Fleet"])

    def post(path: str, permission: str, fn: Callable[[str, str, Any, Dict[str, Any], str], Any], method: str = "POST") -> None:
        def handler(req: Request) -> Any:
            return fn(req.tenant_id, company(req), req.path_params.get("id"), req.json_dict(), req.require_user()["id"])
        router.add(method, BASE + path, handler, permission=permission, tags=["Fleet"])

    # Setup and overview
    post("/setup", WRITE, lambda t, c, i, d, a: svc.setup(t, c))
    post("/sample-data", WRITE, lambda t, c, i, d, a: load_sample_data(svc, t, c, a))
    get("/options", lambda t, c, r: svc.options(t, c), WRITE)
    get("/overview", lambda t, c, r: svc.overview(t, c))
    get("/alerts", lambda t, c, r: {"alerts": svc.alerts(t, c)})
    post("/reminders", WRITE, lambda t, c, i, d, a: svc.send_reminders(t, c))
    get("/report", lambda t, c, r: svc.report(t, c, r.query.get("from"), r.query.get("to")))

    # Vehicles
    get("/vehicles", lambda t, c, r: {"vehicles": svc.list_vehicles(t, c)})
    post("/vehicles", WRITE, lambda t, c, i, d, a: svc.create_vehicle(t, c, d, a))
    get("/vehicles/{id}", lambda t, c, r: svc.vehicle_file(t, c, r.path_params["id"]))
    post("/vehicles/{id}", WRITE, svc.update_vehicle, method="PUT")
    post("/vehicles/{id}/odometer", APPROVE, svc.correct_odometer)
    post("/vehicles/{id}/status", WRITE, svc.retire_vehicle)
    post("/vehicles/{id}/driver", WRITE, svc.assign_driver)
    post("/vehicles/{id}/documents", WRITE, lambda t, c, i, d, a: svc.add_document(t, c, "vehicle", i, d, a))

    # Drivers
    get("/drivers", lambda t, c, r: {"drivers": svc.list_drivers(t, c)})
    post("/drivers", WRITE, lambda t, c, i, d, a: svc.create_driver(t, c, d, a))
    get("/drivers/{id}", lambda t, c, r: svc.driver_file(t, c, r.path_params["id"]))
    post("/drivers/{id}", WRITE, svc.update_driver, method="PUT")
    post("/drivers/{id}/status", WRITE, svc.set_driver_status)
    post("/drivers/{id}/money", WRITE, svc.driver_money)
    post("/drivers/{id}/documents", WRITE, lambda t, c, i, d, a: svc.add_document(t, c, "driver", i, d, a))

    # Papers
    get("/documents", lambda t, c, r: {"documents": svc.list_documents(t, c)})
    get("/documents/{id}/file", lambda t, c, r: svc.document_file(t, c, r.path_params["id"]))
    post("/documents/{id}/remove", WRITE, svc.remove_document)

    # Trips
    get("/trips", lambda t, c, r: {"trips": svc.list_trips(t, c)})
    post("/trips", WRITE, lambda t, c, i, d, a: svc.create_trip(t, c, d, a))
    get("/trips/{id}", lambda t, c, r: svc.get_trip(t, c, r.path_params["id"]))
    post("/trips/{id}", WRITE, svc.update_trip, method="PUT")
    post("/trips/{id}/start", WRITE, lambda t, c, i, d, a: svc.start_trip(t, c, i, d, a, may_override=auth.has_permission(t, a, APPROVE)))
    post("/trips/{id}/log", WRITE, svc.log_route)
    post("/trips/{id}/finish", WRITE, svc.finish_trip)
    post("/trips/{id}/cancel", WRITE, svc.cancel_trip)
    post("/trips/{id}/settle", APPROVE, svc.settle_trip)
    post("/trips/{id}/bill", APPROVE, svc.bill_freight)
    post("/stops/{id}/result", WRITE, svc.finish_stop)
    get("/consignments", lambda t, c, r: {"consignments": svc.list_consignments(t, c)})
    post("/consignments/{id}/dismiss", WRITE, svc.dismiss_consignment)

    # Money
    get("/expenses", lambda t, c, r: {"expenses": svc.list_expenses(t, c)})
    post("/expenses", WRITE, lambda t, c, i, d, a: svc.add_expense(t, c, d, a))
    post("/expenses/{id}/void", APPROVE, svc.void_expense)
    get("/fuel", lambda t, c, r: {"fuel": svc.list_fuel(t, c)})
    post("/fuel", WRITE, lambda t, c, i, d, a: svc.add_fuel(t, c, d, a))
    get("/fastag", lambda t, c, r: svc.fastag(t, c))
    post("/fastag", WRITE, lambda t, c, i, d, a: svc.recharge_fastag(t, c, d, a))

    # Maintenance
    get("/plans", lambda t, c, r: {"plans": svc.list_plans(t, c)})
    post("/plans", WRITE, lambda t, c, i, d, a: svc.add_plan(t, c, d, a))
    post("/plans/{id}/stop", WRITE, svc.stop_plan)
    get("/jobs", lambda t, c, r: {"jobs": svc.list_jobs(t, c)})
    post("/jobs", WRITE, lambda t, c, i, d, a: svc.open_job(t, c, d, a))
    post("/jobs/{id}/finish", WRITE, svc.finish_job)
    post("/jobs/{id}/cancel", WRITE, svc.cancel_job)

    # The driver's own page
    get("/my/trips", lambda t, c, r: svc.my_trips(t, c, r.require_user()["id"]), DRIVE)
    for action in ("start", "log", "finish", "expense", "fuel"):
        post(f"/my/trips/{{id}}/{action}", DRIVE, lambda t, c, i, d, a, action=action: svc.my_action(t, c, i, action, d, a))
    post("/my/stops/{id}/result", DRIVE, svc.my_stop)
