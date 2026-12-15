"""The servers start without looking up their host's name (cad_copilot/httpd.py)."""

import socket
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler

from cad_copilot.desktop.engine import EngineControl
from cad_copilot.httpd import QuickHTTPServer
from cad_copilot.mcp.http import _HttpServer
from cad_copilot.web.server import _WebServer


def test_servers_start_without_a_name_lookup(monkeypatch):
    def lookup(*a):
        raise AssertionError("looked up a host name")  # takes tens of seconds on some computers (macOS)

    monkeypatch.setattr(socket, "getfqdn", lookup)
    monkeypatch.setattr(socket, "gethostbyaddr", lookup)

    class Hello(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

    for cls in (QuickHTTPServer, _WebServer, _HttpServer):
        httpd = cls(("127.0.0.1", 0), Hello)
        try:
            assert httpd.server_name == "127.0.0.1" and httpd.server_port == httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open("http://127.0.0.1:%d/" % httpd.server_port, timeout=10) as r:
                assert r.read() == b"ok"
        finally:
            httpd.shutdown()
            httpd.server_close()


def test_the_apps_control_server_starts_without_a_name_lookup(monkeypatch):
    monkeypatch.setattr(socket, "getfqdn", lambda *a: (_ for _ in ()).throw(AssertionError("looked up a host name")))
    control = EngineControl("key")
    try:
        assert isinstance(control.httpd, QuickHTTPServer) and control.url.startswith("http://127.0.0.1:")
    finally:
        control.close()
