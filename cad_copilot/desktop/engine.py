"""The engine process: FreeCAD, without its GUI, serving the app's interface on a local port.

The app holds the engine's standard input open as a lifeline. Closing it asks
the engine to save and stop; if the app dies, the pipe closes by itself, so an
engine never keeps running unseen.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Sequence

from .freecad import Engine

BOOT_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "engine_boot.py")
PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class EngineError(Exception):
    """The engine did not start (or stopped answering); the message says why."""


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def cookie_header(port: int, token: str) -> str:
    return "cad_copilot_%d=%s" % (port, token)


def fetch_info(port: int, token: str, timeout: float = 3.0) -> Optional[Dict[str, Any]]:
    """The engine's ``/api/info``, or None while nothing (or something else) answers on the port."""
    req = urllib.request.Request("http://127.0.0.1:%d/api/info" % port, headers={"Cookie": cookie_header(port, token)})
    try:
        with _NO_PROXY.open(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return data if isinstance(data, dict) and "version" in data else None


class EngineProcess:
    def __init__(self, engine: Engine, port: int, token: str, config: str, data: str, log_path: str,
                 extra_args: Sequence[str] = ()) -> None:
        self.engine, self.port, self.token = engine, port, token
        self.log_path = log_path
        self.args: List[str] = ["--config", config, "serve", "--managed", "--host", "127.0.0.1",
                                "--port", str(port), "--data", data] + list(extra_args)
        self.proc: Optional["subprocess.Popen[bytes]"] = None
        self.info: Dict[str, Any] = {}

    def start(self) -> None:
        env = dict(os.environ)
        env.update(self.engine.env)
        env.update({
            "CAD_COPILOT_ROOT": PACKAGE_ROOT,
            "CAD_COPILOT_ENGINE_ARGS": json.dumps(self.args),
            "CAD_COPILOT_TOKEN": self.token,
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        kwargs: Dict[str, Any] = {}
        if os.name == "nt":
            # no console window for FreeCADCmd.exe, and Ctrl+C in the app's console is not the engine's
            kwargs["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        with open(self.log_path, "ab") as log:
            log.write(("\n--- %s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(self.engine.command))).encode())
            log.flush()
            try:
                self.proc = subprocess.Popen(self.engine.command + [BOOT_SCRIPT], stdin=subprocess.PIPE, stdout=log,
                                             stderr=subprocess.STDOUT, env=env, cwd=self._cwd(),
                                             **kwargs)
            except OSError as exc:
                raise EngineError("could not start %s: %s" % (self.engine.label, exc))

    def _cwd(self) -> str:
        """The program's own folder, not the projects folder: Windows looks for DLLs (and some programs
        for other files) in the current folder, which must not be one whose contents others can provide."""
        program = self.engine.command[0]
        return os.path.dirname(program) if os.path.isabs(program) else os.path.dirname(BOOT_SCRIPT)

    def poll(self) -> Optional[int]:
        return None if self.proc is None else self.proc.poll()

    def wait_ready(self, timeout: float = 120.0) -> Dict[str, Any]:
        """Wait until the engine answers. Raises EngineError if it exits or takes too long."""
        deadline = time.monotonic() + timeout
        while True:
            code = self.poll()
            if code is not None:
                raise EngineError("%s stopped while starting (exit code %s).\n%s"
                                  % (self.engine.label, code, self.log_tail()))
            info = fetch_info(self.port, self.token, timeout=2.0)
            if info is not None:
                self.info = info
                return info
            if time.monotonic() > deadline:
                self.stop(timeout=2)
                raise EngineError("%s did not answer within %d seconds.\n%s"
                                  % (self.engine.label, timeout, self.log_tail()))
            time.sleep(0.15)

    def stop(self, timeout: float = 20.0) -> Optional[int]:
        """Ask the engine to save and stop (by closing its lifeline); force it after ``timeout`` seconds."""
        proc = self.proc
        if proc is None:
            return None
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        for action in (None, proc.terminate, proc.kill):
            if action is not None:
                try:
                    action()
                except OSError:
                    pass
            try:
                return proc.wait(timeout=timeout if action is None else 5)
            except subprocess.TimeoutExpired:
                continue
        return proc.poll()

    def log_tail(self, lines: int = 12) -> str:
        """The end of this run's part of the engine log, for error messages."""
        try:
            with open(self.log_path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 16000))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            return ""
        text = text.rsplit("\n--- ", 1)[-1]
        tail = [ln for ln in text.splitlines()[1:] if ln.strip()][-lines:]
        return "\n".join("    " + ln for ln in tail)


def describe(engine: Engine, info: Dict[str, Any]) -> str:
    return "FreeCAD %s (%s)" % (info.get("freecad") or "?", engine.label)

