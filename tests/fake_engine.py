"""A stand-in for FreeCAD as the desktop app's engine, for tests of the launcher.

Started like the real one (``<command> engine_boot.py`` with the command line in
``$CAD_COPILOT_ENGINE_ARGS``), it answers ``/api/info`` on the port it is given,
checks the session cookie, and stops with exit code 0 when its standard input
closes or on ``POST /api/quit``. ``POST /crash`` makes it die with exit code 7.
With ``$FAKE_ENGINE_FAIL`` set it prints that text and leaves with exit code 3.

Every start adds a line to ``<data>/starts.log``; a clean stop writes ``<data>/saved``.
"""

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def main() -> None:
    args = json.loads(os.environ["CAD_COPILOT_ENGINE_ARGS"])
    port = int(args[args.index("--port") + 1])
    data = args[args.index("--data") + 1]
    cookie = "cad_copilot_%d=%s" % (port, os.environ["CAD_COPILOT_TOKEN"])
    print("fake engine: %s" % " ".join(sys.argv[1:]))
    if os.environ.get("FAKE_ENGINE_FAIL"):
        print(os.environ["FAKE_ENGINE_FAIL"])
        sys.stdout.flush()
        os._exit(3)
    os.makedirs(data, exist_ok=True)
    with open(os.path.join(data, "starts.log"), "a") as fh:
        fh.write("%d\n" % os.getpid())

    def leave(code: int, saved: bool) -> None:
        if saved:
            open(os.path.join(data, "saved"), "w").close()
        sys.stdout.flush()
        os._exit(code)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if cookie not in (self.headers.get("Cookie") or ""):
                return self.reply(401, {"error": "not signed in"})
            if self.path == "/api/info":
                return self.reply(200, {"version": "test", "freecad": "9.9", "pid": os.getpid(), "args": args,
                                        "boot": sys.argv[1:], "root": os.environ.get("CAD_COPILOT_ROOT")})
            self.reply(404, {})

        def do_POST(self):
            if cookie not in (self.headers.get("Cookie") or ""):
                return self.reply(401, {"error": "not signed in"})
            if self.path == "/crash":
                leave(7, False)
            if self.path == "/api/quit":
                self.reply(200, {"quitting": True})
                threading.Timer(0.1, leave, (0, True)).start()
                return
            self.reply(404, {})

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    sys.stdout.flush()
    sys.stdin.buffer.read()  # the lifeline: returns when the app closes it, or dies
    leave(0, True)


if __name__ == "__main__":
    main()
