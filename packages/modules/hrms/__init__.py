from __future__ import annotations

from typing import Any, Dict

from packages.contracts.module_manifest import ModuleManifest, NavItem
from packages.modules.hrms.migrations import HRMS_MIGRATIONS
from packages.modules.hrms.routes import register_routes
from packages.modules.hrms.service import HRService


def _register_services(services: Dict[str, Any]) -> None:
    services["hrms"] = HRService(services)


def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="hrms",
        name="HR & Payroll",
        version="1.0.0",
        db_prefix="hrms_",
        description="Employees, attendance, leave, payroll with PF, ESI, professional tax and TDS, hiring, appraisals, training & self-service",
        dependencies=["finance"],
        permissions=[
            "hrms.read",             # the directory; every role with "*.read" has it
            "hrms.write",            # HR's work: personal details, attendance, leave records
            "hrms.approve",          # decide leave, corrections and claims for anyone
            "hrms.payroll.view",     # see salaries and payslips
            "hrms.payroll.run",      # set salaries, prepare and pay a payroll
            "hrms.payroll.approve",  # lock a payroll and post it to the ledger
        ],
        nav_items=[
            NavItem(id="hrms", label="HR & Payroll", icon="users", route="#/module/hrms", permission="hrms.write", group="Operations", order=70),
            NavItem(id="my-hr", label="My HR", icon="clock", route="#/module/my-hr", permission="", group="Personal", order=90),
        ],
        migrations=HRMS_MIGRATIONS,
        register_routes=register_routes,
        register_services=_register_services,
        frontend_script="/modules/hrms/ui.js",
    )
