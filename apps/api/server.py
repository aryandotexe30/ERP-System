from __future__ import annotations

import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlparse

from apps.api.app import ERPApplication


def make_handler(erp_app: ERPApplication):
    class ERPHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def _send(self, status: int, headers: dict, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Tenant-ID, X-Company-ID, X-API-Key")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:
            self._send(204, {}, b"")

        def _dispatch(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = {k: v[0] for k, v in parse_qs(parsed.query).items()}

            if path.startswith("/api/"):
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b""
                body = None
                if raw_body:
                    try:
                        body = json.loads(raw_body.decode("utf-8"))
                    except json.JSONDecodeError:
                        self._send(400, {"Content-Type": "application/json"}, b'{"error":"Invalid JSON body"}')
                        return
                hdrs = {k: v for k, v in self.headers.items()}
                status, res_hdrs, res_body = erp_app.handle_api(self.command, path, query, hdrs, body, self.client_address[0])
                self._send(status, res_hdrs, res_body)
                return

            # Serve plugin module UI scripts at /modules/<module_id>/ui.js
            if path.startswith("/modules/"):
                parts = path.strip("/").split("/")
                if len(parts) >= 3:
                    mid = parts[1]
                    rel = "/".join(parts[2:])
                    manifest = erp_app.registry.manifests.get(mid)
                    if manifest and manifest.static_dir:
                        target = os.path.abspath(os.path.join(manifest.static_dir, rel))
                        if target.startswith(os.path.abspath(manifest.static_dir) + os.sep) and os.path.isfile(target):
                            self._serve_file(target)
                            return
                self._send(404, {"Content-Type": "text/plain"}, b"Module asset not found")
                return

            # Serve Web SPA static files
            rel_path = "index.html" if path in ("/", "") else path.lstrip("/")
            candidate = os.path.abspath(os.path.join(erp_app.web_dir, rel_path))
            if not candidate.startswith(os.path.abspath(erp_app.web_dir)) or not os.path.isfile(candidate):
                candidate = os.path.join(erp_app.web_dir, "index.html")
            if os.path.isfile(candidate):
                self._serve_file(candidate)
            else:
                self._send(404, {"Content-Type": "text/plain"}, b"Web UI not found")

        def _serve_file(self, filepath: str) -> None:
            ctype, _ = mimetypes.guess_type(filepath)
            with open(filepath, "rb") as fh:
                data = fh.read()
            self._send(200, {"Content-Type": ctype or "application/octet-stream"}, data)

        def do_GET(self) -> None:
            self._dispatch()

        def do_POST(self) -> None:
            self._dispatch()

        def do_PUT(self) -> None:
            self._dispatch()

        def do_PATCH(self) -> None:
            self._dispatch()

        def do_DELETE(self) -> None:
            self._dispatch()

    return ERPHTTPHandler


class ERPServer(ThreadingHTTPServer):
    request_queue_size = 128  # a page asks for many files at once; the default of 5 drops some of them
    daemon_threads = True


def create_server(erp_app: ERPApplication, host: Optional[str] = None, port: Optional[int] = None) -> ThreadingHTTPServer:
    return ERPServer((host or erp_app.config.host, port if port is not None else erp_app.config.port), make_handler(erp_app))
