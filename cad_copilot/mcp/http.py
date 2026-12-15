"""Streamable HTTP for :class:`~cad_copilot.mcp.server.McpServer`: how the FreeCAD GUI serves MCP clients.

``POST /mcp`` carries one JSON-RPC message. A request gets one ``application/json`` reply (the
server never streams); a notification gets ``202 Accepted``. ``GET`` and ``DELETE`` get ``405``: the
server sends nothing unprompted and keeps no sessions.

Modern requests (``_meta`` names protocol ``2026-07-28``) must mirror the body in the
``MCP-Protocol-Version``, ``Mcp-Method`` and, for ``tools/call``, ``resources/read`` and
``prompts/get``, ``Mcp-Name`` headers; a mismatch is answered with ``400`` and ``HeaderMismatch``.
Legacy clients may send ``MCP-Protocol-Version`` with their negotiated version.

Security: the server listens on 127.0.0.1 only, checks ``Host`` (DNS rebinding) and ``Origin``
(web pages), and every request needs ``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

from .. import __version__
from ..httpd import QuickHTTPServer, let_the_client_finish
from .server import (
    HEADER_MISMATCH,
    INVALID_REQUEST,
    LEGACY_VERSIONS,
    META_VERSION,
    METHOD_NOT_FOUND,
    MODERN_VERSIONS,
    PARSE_ERROR,
    SUPPORTED_VERSIONS,
    UNSUPPORTED_PROTOCOL_VERSION,
    McpServer,
    RpcError,
    dumps,
    error_response,
)

MCP_PATH = "/mcp"
MAX_BODY = 16 * 1024 * 1024
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
NAMED_METHODS = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}
_B64_START, _B64_END = "=?base64?", "?="


def encode_header_value(value: str) -> str:
    """A header-safe form of ``value``: as-is if plain ASCII, else the ``=?base64?...?=`` sentinel."""
    plain = (
        all(c == "\t" or 0x20 <= ord(c) <= 0x7E for c in value)
        and value == value.strip()
        and not (value.startswith(_B64_START) and value.endswith(_B64_END))
    )
    if plain:
        return value
    return _B64_START + base64.b64encode(value.encode("utf-8")).decode("ascii") + _B64_END


def decode_header_value(value: str) -> Optional[str]:
    """Inverse of :func:`encode_header_value`; None for a malformed sentinel."""
    if value.startswith(_B64_START) and value.endswith(_B64_END) and len(value) >= len(_B64_START + _B64_END):
        try:
            return base64.b64decode(value[len(_B64_START):-len(_B64_END)], validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            return None
    return value


def is_loopback_origin(origin: str) -> bool:
    try:
        host = urllib.parse.urlsplit(origin).hostname
    except ValueError:
        return False
    return host in LOOPBACK_HOSTS


def host_allowed(host_header: Optional[str]) -> bool:
    host = (host_header or "").strip().lower()
    if host.startswith("["):  # [::1]:8766
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host in LOOPBACK_HOSTS


class McpHandler(BaseHTTPRequestHandler):
    server_version = "CADCopilot-MCP/" + __version__
    mcp: McpServer  # set on the subclass made by make_http_server
    token: str

    # -- dispatch ------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802 - http.server API
        self._guarded(self._post)

    def do_GET(self) -> None:  # noqa: N802
        self._guarded(self._not_allowed)

    def do_DELETE(self) -> None:  # noqa: N802
        self._guarded(self._not_allowed)

    def do_PUT(self) -> None:  # noqa: N802
        self._guarded(self._not_allowed)

    def _guarded(self, action: Any) -> None:
        try:
            if not host_allowed(self.headers.get("Host")):
                return self._reply(403, error_response(None, INVALID_REQUEST, "this host name is not allowed"))
            origin = self.headers.get("Origin")
            if origin is not None and not is_loopback_origin(origin):
                return self._reply(403, error_response(None, INVALID_REQUEST, "requests from web pages are not allowed"))
            if urllib.parse.urlsplit(self.path).path.rstrip("/") != MCP_PATH:
                return self._reply(404, error_response(None, INVALID_REQUEST, "not found; the MCP endpoint is %s" % MCP_PATH))
            if not self._authorized():
                return self._reply(401, error_response(None, INVALID_REQUEST, "missing or wrong bearer token"))
            action()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client went away

    def _authorized(self) -> bool:
        scheme, _, value = (self.headers.get("Authorization") or "").strip().partition(" ")
        if scheme.lower() != "bearer" or not self.token:
            return False
        return hmac.compare_digest(value.strip().encode("utf-8"), self.token.encode("utf-8"))

    def _not_allowed(self) -> None:
        self._reply(405, error_response(None, INVALID_REQUEST, "method not allowed: send JSON-RPC messages with POST"))

    # -- POST ------------------------------------------------------------------
    def _post(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            length = -1
        if length < 0:
            return self._reply(411, error_response(None, INVALID_REQUEST, "Content-Length is required"))
        if length > MAX_BODY:
            return self._reply(413, error_response(None, INVALID_REQUEST, "message too large"))
        try:
            message = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            return self._reply(400, error_response(None, PARSE_ERROR, "Parse error: %s" % exc))
        if isinstance(message, dict) and isinstance(message.get("method"), str) and "id" in message:
            status, reply = self._request(message)
            return self._reply(status, reply)
        reply = self.mcp.handle(message)  # notification, response, or a 2025-03-26 batch
        if reply is None:
            return self._reply(202, None)
        self._reply(400 if isinstance(reply, dict) and "error" in reply else 200, reply)

    def _request(self, msg: Dict[str, Any]) -> Tuple[int, Any]:
        method, rid = msg["method"], msg["id"]
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        body_version = meta.get(META_VERSION)
        header_version = self.headers.get("MCP-Protocol-Version")
        modern = False
        if body_version is not None:
            problem = self._header_problem(method, params, body_version)
            if problem:
                return 400, error_response(rid, HEADER_MISMATCH, "Header mismatch: " + problem)
            try:
                modern = self.mcp.check_meta(method, params)
            except RpcError as exc:
                return 400, error_response(rid, exc.code, exc.message, exc.data)
        elif header_version is not None and header_version not in LEGACY_VERSIONS:
            if header_version in MODERN_VERSIONS:
                return 400, error_response(rid, HEADER_MISMATCH, "Header mismatch: MCP-Protocol-Version is %s but "
                                           "the body has no _meta %s" % (header_version, META_VERSION))
            return 400, error_response(rid, UNSUPPORTED_PROTOCOL_VERSION, "Unsupported protocol version",
                                       {"supported": list(SUPPORTED_VERSIONS), "requested": header_version})
        reply = self.mcp.handle(msg)
        if modern and "error" in reply and reply["error"].get("code") == METHOD_NOT_FOUND:
            return 404, reply
        return 200, reply

    def _header_problem(self, method: str, params: Dict[str, Any], body_version: Any) -> str:
        expected = [("MCP-Protocol-Version", body_version), ("Mcp-Method", method)]
        if method in NAMED_METHODS:
            expected.append(("Mcp-Name", params.get(NAMED_METHODS[method])))
        for header, body_value in expected:
            value = self.headers.get(header)
            if value is None:
                return "the %s header is missing" % header
            if header == "Mcp-Name":
                value = decode_header_value(value)
            if value != body_value:
                return "%s header value %r does not match body value %r" % (header, value, body_value)
        return ""

    # -- output ----------------------------------------------------------------
    def _reply(self, status: int, body: Any) -> None:
        data = b"" if body is None else dumps(body).encode("utf-8")
        self.send_response(status)
        if body is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if status == 401:
            self.send_header("WWW-Authenticate", 'Bearer realm="cad-copilot"')
        if status == 405:
            self.send_header("Allow", "POST")
        self.end_headers()
        self.wfile.write(data)
        if status >= 400:  # often a refusal, sent before the message was read
            let_the_client_finish(self)

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet unless asked
        if os.environ.get("CAD_COPILOT_HTTP_LOG"):
            super().log_message(fmt, *args)


class _HttpServer(QuickHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = os.name != "nt"  # on Windows it would let a second FreeCAD take the same port


def make_http_server(mcp: McpServer, token: str, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    """An HTTP server for ``mcp`` on 127.0.0.1. Run it with ``serve_forever()`` in a thread."""
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("the MCP endpoint only listens on 127.0.0.1")
    if not token:
        raise ValueError("a token is required")
    handler = type("CopilotMcpHandler", (McpHandler,), {"mcp": mcp, "token": token})
    return _HttpServer((host, port), handler)


def endpoint_url(httpd: ThreadingHTTPServer) -> str:
    host, port = httpd.server_address[:2]
    return "http://%s:%d%s" % (host, port, MCP_PATH)
