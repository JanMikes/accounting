"""Local web UI server — Python stdlib only, no build step (docs/decisions/0006).

Security model (single user, local machine):
- binds to 127.0.0.1 by default;
- rejects requests whose Host header is not localhost/127.0.0.1 or the configured
  `[web] hostname` (DNS-rebinding protection);
- state-changing requests must be JSON with an Origin equal to our own (blocks cross-site POSTs);
- PDFs are looked up by invoice number, never by a client-supplied path.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any, ClassVar
from urllib.parse import parse_qsl, urlsplit

from accounting.bootstrap import Container
from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.numbering import InvoiceNumber
from accounting.interfaces.web import api

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}
LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "localhost"})
MAX_BODY = 64 * 1024


class Handler(BaseHTTPRequestHandler):
    container: ClassVar[Container]
    allowed_hostnames: ClassVar[frozenset[str]] = LOOPBACK_HOSTNAMES
    server_version = "accounting"

    # ── plumbing ──────────────────────────────────────────────────────
    def log_message(self, format: str, *args: Any) -> None:  # quieter than the default
        return

    def _send(
        self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if not content_type.startswith("application/pdf"):  # browser PDF viewers dislike CSP
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'",
            )
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(
            status,
            json.dumps(payload, ensure_ascii=False).encode(),
            "application/json; charset=utf-8",
        )

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        return host.lower() in self.allowed_hostnames

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return False
        parsed = urlsplit(origin)
        address = self.server.server_address
        assert isinstance(address, tuple)
        own_port = address[1]
        return parsed.hostname in self.allowed_hostnames and parsed.port == own_port

    # ── verbs ─────────────────────────────────────────────────────────
    def do_GET(self) -> None:
        if not self._host_ok():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Bad host"})
            return
        url = urlsplit(self.path)
        if url.path in STATIC_FILES:
            name, content_type = STATIC_FILES[url.path]
            body = resources.files("accounting.interfaces.web.static").joinpath(name).read_bytes()
            self._send(HTTPStatus.OK, body, content_type)
            return
        if url.path.startswith("/pdf/"):
            self._pdf(url.path.removeprefix("/pdf/"))
            return
        response = api.handle(self.container, "GET", url.path, dict(parse_qsl(url.query)), None)
        self._json(response.status, response.payload)

    def do_POST(self) -> None:
        if not self._host_ok() or not self._origin_ok():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin request refused"})
            return
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Expected application/json"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Body too large"})
            return
        try:
            body = json.loads(self.rfile.read(length) or b"null")
        except json.JSONDecodeError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON"})
            return
        response = api.handle(self.container, "POST", urlsplit(self.path).path, {}, body)
        self._json(response.status, response.payload)

    def _pdf(self, raw_number: str) -> None:
        try:
            number = InvoiceNumber.parse(raw_number)
        except ValidationError:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        path = self.container.documents.invoice_pdf_path(number)
        if path is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": f"No PDF for {number}"})
            return
        self._send(
            HTTPStatus.OK,
            path.read_bytes(),
            "application/pdf",
            {"Content-Disposition": f'inline; filename="faktura-{number}.pdf"'},
        )


def create_server(
    container: Container,
    host: str = "127.0.0.1",
    port: int = 8765,
    extra_hostnames: frozenset[str] = frozenset(),
) -> ThreadingHTTPServer:
    """`extra_hostnames`: names that resolve to this machine (e.g. accounting.local in /etc/hosts)
    and may appear in Host/Origin headers. Anything else is refused (DNS-rebinding protection)."""
    allowed = LOOPBACK_HOSTNAMES | {h.lower() for h in extra_hostnames}
    handler = type(
        "BoundHandler", (Handler,), {"container": container, "allowed_hostnames": allowed}
    )
    return ThreadingHTTPServer((host, port), handler)
