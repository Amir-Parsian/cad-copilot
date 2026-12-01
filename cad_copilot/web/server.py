"""HTTP server for the web app (standard library only).

JSON API (all paths under ``/api``)::

    GET    /info                              version, FreeCAD version, upload and download formats
    GET    /profiles                          model profiles (never API keys)
    GET    /projects                          list projects
    POST   /projects                          {name, description?, profile?} -> project
    GET    /projects/<id>                     project with files and transcript
    PATCH  /projects/<id>                     {name?, description?, profile?}
    DELETE /projects/<id>
    POST   /projects/<id>/files?name=F[&import=0]   upload (raw request body); adds it to the model
    GET    /projects/<id>/files/<path>        download a project file
    DELETE /projects/<id>/files/<path>
    POST   /projects/<id>/import?name=F       add a project file to the model
    GET    /projects/<id>/model?format=step   download the current model (step, stl, fcstd, ...);
                                           X-Omitted-Meshes lists meshes a CAD format cannot hold
    GET    /projects/<id>/mesh                the model as triangles for the 3D viewer (JSON, see
                                           cad_copilot/scene/model.py); ETag / If-None-Match, gzip
    POST   /projects/<id>/chat                {message, selection?, camera?} -> {turn}
    GET    /projects/<id>/events?turn=T       Server-Sent Events of a turn (replayable)
    POST   /projects/<id>/stop | undo | reset
    POST   /projects/<id>/compact             compact the conversation for the model -> {turn}
    POST   /projects/<id>/approve             {id, decision: run | always | deny}

Requests that change something must carry the ``X-CAD-Copilot`` header. Browsers
only send custom headers from pages on the same origin, so other web sites
cannot drive the copilot through the user's browser. The ``Host`` header is
checked too (against DNS rebinding) when the server listens on a loopback
address.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import socket
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .. import ICON_PATH, __version__
from .store import StoreError

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
CSRF_HEADER = "X-CAD-Copilot"
MAX_JSON_BYTES = 1024 * 1024
DEFAULT_MAX_UPLOAD = 512 * 1024 * 1024
LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}

_PID = r"(?P<pid>[0-9a-f]{12})"
ROUTES: List[Tuple[str, "re.Pattern[str]", str]] = [
    (method, re.compile("^%s$" % pattern), name)
    for method, pattern, name in (
        ("GET", r"/", "index"),
        ("GET", r"/favicon\.svg", "favicon"),
        ("GET", r"/static/(?P<path>[\w.\-]+)", "static"),
        ("GET", r"/api/info", "info"),
        ("GET", r"/api/profiles", "profiles"),
        ("GET", r"/api/projects", "list_projects"),
        ("POST", r"/api/projects", "create_project"),
        ("GET", r"/api/projects/%s" % _PID, "get_project"),
        ("PATCH", r"/api/projects/%s" % _PID, "update_project"),
        ("DELETE", r"/api/projects/%s" % _PID, "delete_project"),
        ("POST", r"/api/projects/%s/files" % _PID, "upload"),
        ("GET", r"/api/projects/%s/files/(?P<path>.+)" % _PID, "download_file"),
        ("DELETE", r"/api/projects/%s/files/(?P<path>.+)" % _PID, "delete_file"),
        ("POST", r"/api/projects/%s/import" % _PID, "import_file"),
        ("GET", r"/api/projects/%s/model" % _PID, "download_model"),
        ("GET", r"/api/projects/%s/mesh" % _PID, "mesh"),
        ("POST", r"/api/projects/%s/chat" % _PID, "chat"),
        ("GET", r"/api/projects/%s/events" % _PID, "events"),
        ("POST", r"/api/projects/%s/stop" % _PID, "stop"),
        ("POST", r"/api/projects/%s/undo" % _PID, "undo"),
        ("POST", r"/api/projects/%s/reset" % _PID, "reset"),
        ("POST", r"/api/projects/%s/compact" % _PID, "compact"),
        ("POST", r"/api/projects/%s/approve" % _PID, "approve"),
    )
]

_CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                  ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
_CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
        "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")


class HttpError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class WebApp:
    """Routes requests to a :class:`~cad_copilot.web.service.ProjectService`."""

    def __init__(self, service: Any, allowed_hosts: Optional[Iterable[str]] = None,
                 max_upload: int = DEFAULT_MAX_UPLOAD, keepalive: float = 15.0) -> None:
        self.service = service
        self.allowed_hosts = None if allowed_hosts is None else {h.lower() for h in allowed_hosts}
        self.max_upload = max_upload
        self.keepalive = keepalive

    def host_allowed(self, host_header: Optional[str]) -> bool:
        if self.allowed_hosts is None:
            return True
        host = (host_header or "").strip().lower()
        if host.startswith("["):  # [::1]:8765
            host = host[1:].split("]", 1)[0]
        elif host.count(":") == 1:
            host = host.split(":", 1)[0]
        return host in self.allowed_hosts


class Handler(BaseHTTPRequestHandler):
    server_version = "CADCopilot/" + __version__
    app: WebApp  # set on the subclass made by make_server

    # -- dispatch ---------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def _dispatch(self, method: str) -> None:
        url = urllib.parse.urlsplit(self.path)
        self.query = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            if not self.app.host_allowed(self.headers.get("Host")):
                raise HttpError(403, "this host name is not allowed; open the app via localhost")
            if method != "GET" and self.headers.get(CSRF_HEADER) is None:
                raise HttpError(403, "missing %s header" % CSRF_HEADER)
            handler, params = self._route(method, url.path)
            handler(**params)
        except HttpError as exc:
            self._error(exc.status, str(exc))
        except StoreError as exc:
            self._error(exc.status, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser went away
        except Exception as exc:  # pragma: no cover - unexpected
            self.log_error("internal error: %r", exc)
            self._error(500, "%s: %s" % (type(exc).__name__, exc))

    def _route(self, method: str, path: str) -> Tuple[Callable[..., None], Dict[str, str]]:
        allowed = []
        for m, pattern, name in ROUTES:
            match = pattern.match(path)
            if match:
                if m == method:
                    params = {k: urllib.parse.unquote(v) for k, v in match.groupdict().items()}
                    return getattr(self, "h_" + name), params
                allowed.append(m)
        if allowed:
            raise HttpError(405, "method not allowed")
        raise HttpError(404, "not found")

    # -- helpers ------------------------------------------------------------
    def _headers(self, status: int, ctype: str, length: Optional[int] = None, extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body), {"Cache-Control": "no-store"})
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        try:
            self._json({"error": message}, status)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _body_json(self) -> Dict[str, Any]:
        length = self._length()
        if length > MAX_JSON_BYTES:
            raise HttpError(413, "request too large")
        raw = self.rfile.read(length) if length else b""
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise HttpError(400, "invalid JSON")
        if not isinstance(data, dict):
            raise HttpError(400, "expected a JSON object")
        return data

    def _length(self) -> int:
        try:
            return max(0, int(self.headers.get("Content-Length") or 0))
        except ValueError:
            raise HttpError(400, "bad Content-Length")

    def _send_file(self, path: str, download_name: Optional[str] = None, ctype: Optional[str] = None,
                   cache: str = "no-store", headers: Optional[Dict[str, str]] = None) -> None:
        size = os.path.getsize(path)
        extra = {"Cache-Control": cache}
        extra.update(headers or {})
        if download_name is not None:
            extra["Content-Disposition"] = content_disposition(download_name)
            # files are data: never let one run scripts, even an SVG opened directly
            extra["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        else:
            extra["Content-Security-Policy"] = _CSP
        ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
        self._headers(200, ctype, size, extra)
        with open(path, "rb") as fh:
            shutil.copyfileobj(fh, self.wfile, 1024 * 1024)

    @property
    def svc(self) -> Any:
        return self.app.service

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter than the default
        if os.environ.get("CAD_COPILOT_HTTP_LOG"):
            super().log_message(fmt, *args)

    # -- static ---------------------------------------------------------------
    def h_index(self) -> None:
        self._send_file(os.path.join(STATIC_DIR, "index.html"), ctype=_CONTENT_TYPES[".html"], cache="no-cache")

    def h_favicon(self) -> None:
        self._send_file(ICON_PATH, ctype=_CONTENT_TYPES[".svg"], cache="max-age=86400")

    def h_static(self, path: str) -> None:
        full = os.path.join(STATIC_DIR, path)
        ext = os.path.splitext(path)[1].lower()
        if path.startswith(".") or ext not in _CONTENT_TYPES or not os.path.isfile(full):
            raise HttpError(404, "not found")
        self._send_file(full, ctype=_CONTENT_TYPES[ext], cache="no-cache")

    # -- api ------------------------------------------------------------------
    def h_info(self) -> None:
        info = self.svc.info()
        info["max_upload_bytes"] = self.app.max_upload
        self._json(info)

    def h_profiles(self) -> None:
        self._json(self.svc.profiles())

    def h_list_projects(self) -> None:
        self._json({"projects": self.svc.list_projects()})

    def h_create_project(self) -> None:
        data = self._body_json()
        self._json(self.svc.create_project(data.get("name"), data.get("description", ""), data.get("profile", "")), 201)

    def h_get_project(self, pid: str) -> None:
        self._json(self.svc.project(pid))

    def h_update_project(self, pid: str) -> None:
        self._json(self.svc.update_project(pid, self._body_json()))

    def h_delete_project(self, pid: str) -> None:
        self.svc.delete_project(pid)
        self._json({"deleted": pid})

    def h_upload(self, pid: str) -> None:
        if self.headers.get("Content-Length") is None:
            raise HttpError(411, "Content-Length is required")
        length = self._length()
        if length > self.app.max_upload:
            raise HttpError(413, "the file is larger than the %d MB upload limit" % (self.app.max_upload // (1024 * 1024)))
        name = self.query.get("name") or ""
        add = self.query.get("import", "1").lower() not in ("0", "false", "no")
        self._json(self.svc.upload(pid, name, self.rfile, length, add_to_model=add), 201)

    def h_download_file(self, pid: str, path: str) -> None:
        full = self.svc.file_path(pid, path)
        self._send_file(full, os.path.basename(full))

    def h_delete_file(self, pid: str, path: str) -> None:
        self._json({"files": self.svc.delete_file(pid, path)})

    def h_import_file(self, pid: str) -> None:
        result = self.svc.import_file(pid, self.query.get("name") or "")
        result["files"] = self.svc.store.list_files(pid)
        self._json(result)

    def h_download_model(self, pid: str) -> None:
        path, name, omitted = self.svc.export_model(pid, self.query.get("format") or "step")
        # meshes the format cannot hold, as a percent-encoded JSON list
        headers = {"X-Omitted-Meshes": urllib.parse.quote(json.dumps(omitted))} if omitted else {}
        try:
            self._send_file(path, name, headers=headers)
        finally:
            shutil.rmtree(os.path.dirname(path), ignore_errors=True)

    def h_mesh(self, pid: str) -> None:
        mesh = self.svc.mesh(pid)
        headers = {"Cache-Control": "no-cache", "ETag": mesh.etag, "Vary": "Accept-Encoding"}
        if mesh.etag in [t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")]:
            self._headers(304, "application/json; charset=utf-8", None, headers)
            return
        body = mesh.body
        if "gzip" in (self.headers.get("Accept-Encoding") or "").lower():
            body = mesh.gzipped()
            headers["Content-Encoding"] = "gzip"
        self._headers(200, "application/json; charset=utf-8", len(body), headers)
        self.wfile.write(body)

    def h_chat(self, pid: str) -> None:
        data = self._body_json()
        self._json({"turn": self.svc.start_turn(pid, data.get("message"), data.get("selection"), data.get("camera"))},
                   202)

    def h_events(self, pid: str) -> None:
        turn = self.svc.turn(pid, self.query.get("turn") or "")
        since = 0
        last = self.headers.get("Last-Event-ID")  # set by EventSource when it reconnects
        try:
            since = int(last) + 1 if last is not None else int(self.query.get("since") or 0)
        except ValueError:
            since = 0
        self._headers(200, "text/event-stream; charset=utf-8", None,
                      {"Cache-Control": "no-store", "X-Accel-Buffering": "no", "Connection": "close"})
        self.close_connection = True
        while True:
            events, done = turn.wait(since, self.app.keepalive)
            out = []
            for ev in events:
                out.append("id: %d\ndata: %s\n\n" % (ev["seq"], json.dumps(ev, ensure_ascii=False)))
                since = ev["seq"] + 1
            if not out and not done:
                out.append(": keep-alive\n\n")
            if out:
                self.wfile.write("".join(out).encode("utf-8"))
                self.wfile.flush()
            if done and since >= len(turn.events):
                return

    def h_stop(self, pid: str) -> None:
        self._json({"stopping": self.svc.stop(pid)})

    def h_undo(self, pid: str) -> None:
        self._json({"undone": self.svc.undo_turn(pid)})

    def h_reset(self, pid: str) -> None:
        self.svc.reset_chat(pid)
        self._json({"reset": True})

    def h_compact(self, pid: str) -> None:
        self._json({"turn": self.svc.start_compact(pid)}, 202)

    def h_approve(self, pid: str) -> None:
        data = self._body_json()
        self.svc.answer_approval(pid, str(data.get("id") or ""), str(data.get("decision") or ""))
        self._json({"ok": True})


def content_disposition(name: str) -> str:
    """attachment header with an ASCII fallback and the exact (UTF-8) name for modern browsers."""
    ascii_name = name.encode("ascii", "replace").decode("ascii").replace("?", "_").replace('"', "_").replace("\\", "_")
    return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_name, urllib.parse.quote(name, safe=""))


def is_loopback(host: str) -> bool:
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return any(info[4][0].startswith("127.") or info[4][0] == "::1"
                   for info in socket.getaddrinfo(host, None))
    except OSError:
        return False


def make_server(service: Any, host: str = "127.0.0.1", port: int = 8765, allow_hosts: Iterable[str] = (),
                max_upload: int = DEFAULT_MAX_UPLOAD) -> ThreadingHTTPServer:
    """An HTTP server for ``service``. Host checking is on when listening on a loopback address."""
    allowed: Optional[set] = None
    if is_loopback(host):
        allowed = set(LOOPBACK_NAMES) | {host.lower()} | {h.lower() for h in allow_hosts}
    elif allow_hosts:
        allowed = {h.lower() for h in allow_hosts}
    app = WebApp(service, allowed, max_upload)
    handler = type("CopilotHandler", (Handler,), {"app": app})
    ThreadingHTTPServer.allow_reuse_address = True
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    httpd.app = app  # type: ignore[attr-defined]
    return httpd


def serve(host: str = "127.0.0.1", port: int = 8765, data_dir: Optional[str] = None, open_browser: bool = False,
          settings_path: Optional[str] = None, allow_hosts: Iterable[str] = (), max_upload_mb: int = 512) -> int:
    """Run the web app. FreeCAD must be importable; it runs on the calling (main) thread."""
    from ..config import data_dir as default_data_dir
    from ..config import load_settings
    from .service import FreeCADBackend, FreeCADWorker, ProjectService
    from .store import ProjectStore

    worker = FreeCADWorker()
    worker.bind()
    store = ProjectStore(data_dir or default_data_dir())
    service = ProjectService(store, FreeCADBackend(), worker, settings_loader=lambda: load_settings(settings_path))
    httpd = make_server(service, host, port, allow_hosts, max_upload_mb * 1024 * 1024)
    shown = "localhost" if is_loopback(host) else host
    url = "http://%s:%d/" % (shown if ":" not in shown else "[%s]" % shown, httpd.server_address[1])
    print("CAD Copilot web app %s (FreeCAD %s)" % (__version__, service.freecad_version() or "?"))
    print("Projects: %s" % store.root)
    print("Open %s  (Ctrl+C to stop)" % url)
    if not is_loopback(host):
        print("WARNING: listening on %s without authentication. Anyone who can reach this address can use the "
              "copilot, your API keys and the projects. Put it behind an authenticating proxy." % host, file=sys.stderr)
    sys.stdout.flush()
    thread = threading.Thread(target=httpd.serve_forever, name="cad-copilot-http", daemon=True)
    thread.start()
    if open_browser:
        import webbrowser

        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        worker.run()  # FreeCAD jobs run here, on the main thread
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        service.shutdown()
        httpd.shutdown()
        httpd.server_close()
    return 0
