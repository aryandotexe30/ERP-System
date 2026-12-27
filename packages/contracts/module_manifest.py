from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass
class NavItem:
    id: str
    label: str
    route: str
    icon: str = "box"
    permission: str = ""
    group: str = "Modules"
    order: int = 50


@dataclass
class ModuleManifest:
    id: str
    name: str
    version: str
    db_prefix: str
    description: str = ""
    dependencies: List[str] = field(default_factory=list)
    permissions: List[str] = field(default_factory=list)
    nav_items: List[NavItem] = field(default_factory=list)
    migrations: List[Tuple[str, str]] = field(default_factory=list)
    register_routes: Optional[Callable[[Any, Dict[str, Any]], None]] = None
    register_services: Optional[Callable[[Dict[str, Any]], None]] = None
    frontend_script: Optional[str] = None
    static_dir: Optional[str] = None
    is_core_bundle: bool = False
