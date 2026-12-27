from __future__ import annotations

from typing import Any, Dict, List

from packages.modules.projects.common import PROJECT_ROLES
from packages.modules.projects.resources import ResourcesMixin


class ProjectsService(ResourcesMixin):
    """Project management and services (PSA)."""

    def setup(self, tid: str, cid: str, actor: str) -> Dict[str, Any]:
        """Create the team-member role and the ready-made templates. Safe to repeat."""
        with self.db.transaction(tid):
            existing = {r["name"] for r in self.auth.list_roles(tid)}
            created: List[str] = [name for name in PROJECT_ROLES if name not in existing]
            for name in created:
                self.auth.create_role(tid, name, PROJECT_ROLES[name], "Created by Projects")
            return {"roles_created": created, "templates_added": self.add_starter_templates(tid, cid, actor)["added"]}

    def options(self, tid: str, cid: str) -> Dict[str, Any]:
        """Choices for the planning forms."""
        pick = lambda rows, *keys: [{k: r[k] for k in ("id", *keys)} for r in rows]  # noqa: E731
        return {
            "customers": pick(self._customers(tid, cid), "name"), "vendors": pick(self._vendors(tid, cid), "name"),
            "people": pick([p for p in self.list_people(tid, cid) if p["status"] == "active"], "name", "designation"),
            "templates": pick(self.list_templates(tid, cid), "name", "description", "billing_method", "work_week"),
            "users": pick(self.auth.list_users(tid), "full_name"), "hr_installed": self._hr() is not None,
        }

    def time_options(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Projects and tasks that hours can be recorded on."""
        out = []
        for p in self._rows("proj_projects", tid, "project_no DESC", company_id=cid):
            if p["status"] not in ("completed", "cancelled"):
                tasks = self._rows("proj_tasks", tid, "seq", project_id=p["id"])
                parents = {t["parent_id"] for t in tasks}
                out.append({**{k: p[k] for k in ("id", "project_no", "name")}, "billable": p["billing_method"] != "non_billable",
                            "tasks": [{"id": t["id"], "name": t["name"], "is_billable": t["is_billable"]} for t in tasks if t["kind"] == "task" and t["id"] not in parents]})
        return out
