from __future__ import annotations

import ipaddress
import json
import mimetypes
import os
import ssl
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlparse

from apps.api.app import ERPApplication


CA_ADDRESS = "/tarasai-certificate.crt"
NOT_PRIVATE = "This connection is not encrypted, so signing in from another device is switched off. Open TarasAI by its https:// address."
SAFETY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-src 'self' blob:; "
                               "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def make_handler(erp_app: ERPApplication):
    class ERPHTTPHandler(BaseHTTPRequestHandler):
        timeout = 120  # seconds for a silent connection

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def _send(self, status: int, headers: dict, body: bytes) -> None:
            self.send_response(status)
            for k, v in {**SAFETY_HEADERS, **headers}.items():
                for value in v if isinstance(v, list) else [v]:
                    self.send_header(k, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _is_private(self) -> bool:
            """Nobody on the network can read along: HTTPS, or the browser runs on this same computer."""
            host = self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]").lower()
            return (
                self.server.https  # type: ignore[attr-defined]
                or ipaddress.ip_address(self.client_address[0]).is_loopback or host in ("localhost", "127.0.0.1", "::1")
                or self.headers.get("X-Forwarded-Proto", "").lower() == "https" or os.environ.get("ALLOW_PLAIN_HTTP") == "1"
            )

        def do_OPTIONS(self) -> None:
            self._send(204, {}, b"")

        def _dispatch(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = {k: v[0] for k, v in parse_qs(parsed.query).items()}

            if path == CA_ADDRESS and erp_app.ca_file:
                self._serve_file(erp_app.ca_file, "application/x-x509-ca-cert")
                return

            if path.startswith("/api/"):
                if not self._is_private():
                    self._send(403, {"Content-Type": "application/json"}, json.dumps({"error": NOT_PRIVATE}).encode())
                    return
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b""
                body = None
                if raw_body:
                    try:
                        body = json.loads(raw_body.decode("utf-8"))
                    except json.JSONDecodeError:
                        self._send(400, {"Content-Type": "application/json"}, b'{"error":"Invalid JSON body"}')
                        return
                hdrs = {k: v for k, v in self.headers.items() if k.lower() != "x-erp-https"}
                if self.server.https:  # type: ignore[attr-defined]
                    hdrs["X-ERP-HTTPS"] = "1"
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

        def _serve_file(self, filepath: str, ctype: Optional[str] = None) -> None:
            ctype = ctype or mimetypes.guess_type(filepath)[0]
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
    https = False

    def use_https(self, cert_file: str, key_file: str) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert_file, key_file)
        # The handshake waits for the first read, which is in the visitor's own thread: a slow one holds nobody else up.
        self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.https = True

    def handle_error(self, request: object, client_address: object) -> None:
        if not isinstance(sys.exc_info()[1], (ssl.SSLError, ConnectionError, TimeoutError)):  # visitors who hang up are no news
            super().handle_error(request, client_address)


def create_server(erp_app: ERPApplication, host: Optional[str] = None, port: Optional[int] = None) -> ERPServer:
    return ERPServer((host or erp_app.config.host, port if port is not None else erp_app.config.port), make_handler(erp_app))
