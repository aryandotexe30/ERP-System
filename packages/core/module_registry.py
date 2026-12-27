from __future__ import annotations

import importlib
import logging
import os
from typing import Any, Dict, List

from packages.contracts.module_manifest import ModuleManifest
from packages.core.db.migrations import MigrationRunner

logger = logging.getLogger(__name__)


class ModuleRegistry:
    """Auto-discovers packages/modules/* exposing get_manifest()."""

    def __init__(self, modules_dir: str = "packages/modules") -> None:
        self.modules_dir = modules_dir
        self.manifests: Dict[str, ModuleManifest] = {}
        self.load_order: List[str] = []

    def discover(self) -> List[ModuleManifest]:
        if not os.path.isdir(self.modules_dir):
            return []
        found: Dict[str, ModuleManifest] = {}
        for entry in sorted(os.listdir(self.modules_dir)):
            pkg_path = os.path.join(self.modules_dir, entry)
            if entry.startswith("_") or not os.path.isdir(pkg_path):
                continue
            if not os.path.isfile(os.path.join(pkg_path, "__init__.py")):
                continue
            mod_name = f"packages.modules.{entry}"
            mod = importlib.import_module(mod_name)
            getter = getattr(mod, "get_manifest", None)
            if not callable(getter):
                logger.warning("Skipping %s: no get_manifest()", mod_name)
                continue
            manifest = getter()
            if manifest.static_dir is None:
                candidate = os.path.join(pkg_path, "static")
                if os.path.isdir(candidate):
                    manifest.static_dir = candidate
            found[manifest.id] = manifest

        self.manifests = found
        self.load_order = self._topological_sort(found)
        return [found[mid] for mid in self.load_order]

    @staticmethod
    def _topological_sort(manifests: Dict[str, ModuleManifest]) -> List[str]:
        visited = set()
        visiting = set()
        order: List[str] = []

        def visit(mid: str) -> None:
            if mid in visited:
                return
            if mid in visiting:
                raise RuntimeError(f"Circular module dependency detected at '{mid}'")
            visiting.add(mid)
            for dep in manifests[mid].dependencies:
                if dep in manifests:
                    visit(dep)
            visiting.remove(mid)
            visited.add(mid)
            order.append(mid)

        for mid in sorted(manifests.keys()):
            visit(mid)
        return order

    def boot(self, migrator: MigrationRunner, router: Any, services: Dict[str, Any]) -> None:
        # 1. Run migrations for all discovered modules in dependency order
        for mid in self.load_order:
            m = self.manifests[mid]
            if m.migrations:
                migrator.run(m.id, m.migrations)

        # 2. Register module services (so contracts like Finance & Inventory are available)
        for mid in self.load_order:
            m = self.manifests[mid]
            if m.register_services:
                m.register_services(services)

        # 3. Register HTTP routes (tag each route with its owning module_id)
        for mid in self.load_order:
            m = self.manifests[mid]
            if m.register_routes:
                before = len(router.routes)
                m.register_routes(router, services)
                for route in router.routes[before:]:
                    if getattr(route, "module_id", None) is None:
                        route.module_id = m.id

    def metadata_list(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for mid in self.load_order:
            m = self.manifests[mid]
            out.append(
                {
                    "id": m.id,
                    "name": m.name,
                    "version": m.version,
                    "db_prefix": m.db_prefix,
                    "description": m.description,
                    "dependencies": m.dependencies,
                    "permissions": m.permissions,
                    "frontend_script": m.frontend_script,
                    "nav_items": [
                        {
                            "id": n.id,
                            "label": n.label,
                            "route": n.route,
                            "icon": n.icon,
                            "permission": n.permission,
                            "group": n.group,
                            "order": n.order,
                        }
                        for n in m.nav_items
                    ],
                }
            )
        return out
