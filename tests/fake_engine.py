"""A stand-in for FreeCAD as the desktop app's engine, for tests of the launcher.

Started like the real one (``<command> engine_boot.py`` with the command line in
``$CAD_COPILOT_ENGINE_ARGS``), it answers ``/api/info`` on the port it is given,
checks the session cookie, and stops with exit code 0 when its standard input
closes or on ``POST /api/quit``. ``POST /crash`` makes it die with exit code 7.
``POST /hang`` makes it hang as FreeCAD does in an operation that never ends: holding Python's
global lock, so that nothing in it answers any more, not even its lifeline. With ``?child=1`` it
first starts a child process (its id in ``<data>/child.pid``). With ``$FAKE_ENGINE_STUBBORN`` set
it ignores SIGTERM.
With ``$FAKE_ENGINE_FAIL`` set it prints that text and leaves with exit code 3.

Every start adds a line to ``<data>/starts.log``; a clean stop writes ``<data>/saved``.
"""

import json
import os
import signal
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STARTED = time.time()


class Server(ThreadingHTTPServer):
    """Starts at once, like the app's own servers (cad_copilot/httpd.py): no host name lookup."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main() -> None:
    args = json.loads(os.environ["CAD_COPILOT_ENGINE_ARGS"])
    port = int(args[args.index("--port") + 1])
    data = args[args.index("--data") + 1]
    cookie = "cad_copilot_%d=%s" % (port, os.environ["CAD_COPILOT_TOKEN"])
    print("fake engine: %s" % " ".join(sys.argv[1:]))
    print("fake engine: started at %s" % time.strftime("%H:%M:%S", time.localtime(STARTED)))
    if os.environ.get("FAKE_ENGINE_FAIL"):
        print(os.environ["FAKE_ENGINE_FAIL"])
        sys.stdout.flush()
        os._exit(3)
    os.makedirs(data, exist_ok=True)
    if os.environ.get("FAKE_ENGINE_STUBBORN") and hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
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
                                        "boot": sys.argv[1:], "root": os.environ.get("CAD_COPILOT_ROOT"),
                                        "control": {"url": os.environ.get("CAD_COPILOT_CONTROL"),
                                                    "key": os.environ.get("CAD_COPILOT_CONTROL_KEY")}})
            self.reply(404, {})

        def do_POST(self):
            if cookie not in (self.headers.get("Cookie") or ""):
                return self.reply(401, {"error": "not signed in"})
            if self.path == "/crash":
                leave(7, False)
            if self.path.startswith("/hang"):
                if "child=1" in self.path:
                    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
                    with open(os.path.join(data, "child.pid"), "w") as fh:
                        fh.write(str(child.pid))
                self.reply(200, {"hanging": True})
                self.wfile.flush()
                # a C loop that never lets go of the global lock, like OpenCASCADE in a boolean
                threading.Thread(target=lambda: sum(range(1 << 62)), daemon=True).start()
                return
            if self.path == "/api/quit":
                self.reply(200, {"quitting": True})
                threading.Timer(0.1, leave, (0, True)).start()
                return
            self.reply(404, {})

    httpd = Server(("127.0.0.1", port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    # in the engine log, which a test that times out shows: where the time went
    print("fake engine: listening at %s, %.1f s after it started" % (time.strftime("%H:%M:%S"), time.time() - STARTED))
    sys.stdout.flush()
    sys.stdin.buffer.read()  # the lifeline: returns when the app closes it, or dies
    leave(0, True)


if __name__ == "__main__":
    main()
