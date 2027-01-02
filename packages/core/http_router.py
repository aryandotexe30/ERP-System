from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


class HTTPError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class Redirect(Exception):
    """Raised by a route to send the browser to another address."""

    def __init__(self, location: str) -> None:
        super().__init__(location)
        self.location = location


@dataclass
class Request:
    method: str
    path: str
    path_params: Dict[str, str] = field(default_factory=dict)
    query: Dict[str, str] = field(default_factory=dict)
    headers: Dict[str, str] = field(default_factory=dict)
    body: Any = None
    tenant_id: str = "default"
    company_id: str = ""
    user: Optional[Dict[str, Any]] = None
    ip_address: str = ""
    cookies: Dict[str, str] = field(default_factory=dict)
    set_cookies: List[str] = field(default_factory=list)  # whole Set-Cookie values to send back with the answer

    def require_user(self) -> Dict[str, Any]:
        if not self.user:
            raise HTTPError(401, "Authentication required")
        return self.user

    def json_dict(self) -> Dict[str, Any]:
        if self.body is None:
            return {}
        if isinstance(self.body, dict):
            return self.body
        raise HTTPError(400, "JSON object body expected")


RouteHandler = Callable[[Request], Any]


@dataclass
class Route:
    method: str
    template: str
    regex: re.Pattern
    handler: RouteHandler
    permission: str = ""
    require_auth: bool = True
    tags: List[str] = field(default_factory=list)
    summary: str = ""
    module_id: Optional[str] = None


class Router:
    """Zero-dependency HTTP router with RBAC middleware & OpenAPI 3.0 schema generator."""

    def __init__(self) -> None:
        self.routes: List[Route] = []

    def add(
        self,
        method: str,
        template: str,
        handler: RouteHandler,
        permission: str = "",
        require_auth: bool = True,
        tags: Optional[List[str]] = None,
        summary: str = "",
    ) -> None:
        escaped = re.sub(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", r"(?P<\1>[^/]+)", template)
        pattern = re.compile(f"^{escaped}$")
        self.routes.append(
            Route(
                method=method.upper(),
                template=template,
                regex=pattern,
                handler=handler,
                permission=permission,
                require_auth=require_auth,
                tags=tags or [],
                summary=summary,
            )
        )

    def get(self, template: str, **kwargs: Any) -> Callable[[RouteHandler], RouteHandler]:
        def deco(fn: RouteHandler) -> RouteHandler:
            self.add("GET", template, fn, **kwargs)
            return fn
        return deco

    def post(self, template: str, **kwargs: Any) -> Callable[[RouteHandler], RouteHandler]:
        def deco(fn: RouteHandler) -> RouteHandler:
            self.add("POST", template, fn, **kwargs)
            return fn
        return deco

    def put(self, template: str, **kwargs: Any) -> Callable[[RouteHandler], RouteHandler]:
        def deco(fn: RouteHandler) -> RouteHandler:
            self.add("PUT", template, fn, **kwargs)
            return fn
        return deco

    def patch(self, template: str, **kwargs: Any) -> Callable[[RouteHandler], RouteHandler]:
        def deco(fn: RouteHandler) -> RouteHandler:
            self.add("PATCH", template, fn, **kwargs)
            return fn
        return deco

    def delete(self, template: str, **kwargs: Any) -> Callable[[RouteHandler], RouteHandler]:
        def deco(fn: RouteHandler) -> RouteHandler:
            self.add("DELETE", template, fn, **kwargs)
            return fn
        return deco

    def match(self, method: str, path: str) -> Tuple[Optional[Route], Dict[str, str]]:
        m = method.upper()
        for route in self.routes:
            if route.method != m:
                continue
            hit = route.regex.match(path)
            if hit:
                return route, hit.groupdict()
        return None, {}

    def openapi_spec(self, title: str = "MSME ERP API", version: str = "1.0.0") -> Dict[str, Any]:
        paths: Dict[str, Any] = {}
        for r in self.routes:
            paths.setdefault(r.template, {})[r.method.lower()] = {
                "summary": r.summary or f"{r.method} {r.template}",
                "tags": r.tags,
                "security": [{"bearerAuth": []}] if r.require_auth else [],
                "x-permission": r.permission,
                "responses": {"200": {"description": "OK"}, "400": {"description": "Bad Request"}, "401": {"description": "Unauthorized"}},
            }
        return {
            "openapi": "3.0.3",
            "info": {"title": title, "version": version},
            "components": {"securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}},
            "paths": paths,
        }


def json_response(data: Any, status: int = 200) -> Tuple[int, Dict[str, str], bytes]:
    payload = json.dumps(data, default=str).encode("utf-8")
    return status, {"Content-Type": "application/json; charset=utf-8"}, payload
