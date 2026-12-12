"""Which program has a project open: the desktop app (or web server), or the FreeCAD add-on.

Both keep the project's ``model.FCStd`` open and save it after every change, so two programs with
the same project open would overwrite each other's work. The one that opens a project writes
``<project>/.lock.json`` (its process id, host and kind) and removes it when it closes the project;
the other refuses to open the project while that process is alive (the add-on lets the user open it
anyway after a warning). A lock left by a program that crashed names a process that is gone and is
taken over silently.

Nothing here imports FreeCAD.
"""

from __future__ import annotations

import json
import os
import socket
import time
import uuid
from typing import Any, Dict, Optional

LOCK_FILE = ".lock.json"

#: who holds a lock, for messages
APPS = {
    "desktop": "the CAD Copilot desktop app",
    "web": "the CAD Copilot web server",
    "freecad": "FreeCAD (the CAD Copilot add-on)",
}


class ProjectLocked(Exception):
    """The project is open in another program; ``holder`` is its lock."""

    def __init__(self, holder: Dict[str, Any]) -> None:
        super().__init__("This project is open in %s. Close it there first." % describe(holder))
        self.holder = holder


def lock_path(project_dir: str) -> str:
    return os.path.join(project_dir, LOCK_FILE)


def _host() -> str:
    try:
        return socket.gethostname()
    except Exception:  # pragma: no cover
        return ""


def pid_alive(pid: int) -> bool:
    """Whether a process with this id runs on this computer."""
    if pid <= 0:
        return False
    if os.name == "nt":  # os.kill would end the process on Windows
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # someone else's process
        return True
    except OSError:
        return False
    return True


def read(project_dir: str) -> Optional[Dict[str, Any]]:
    """The project's lock as written, or None."""
    try:
        with open(lock_path(project_dir), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_ours(lock: Dict[str, Any]) -> bool:
    return lock.get("pid") == os.getpid() and lock.get("host", "") == _host()


def holder(project_dir: str) -> Optional[Dict[str, Any]]:
    """The lock of another program that has the project open now, or None. A lock from another
    computer (a shared folder) counts as held: its process cannot be checked from here."""
    lock = read(project_dir)
    if lock is None or is_ours(lock):
        return None
    try:
        pid = int(lock.get("pid") or 0)
    except (TypeError, ValueError):
        return None
    if lock.get("host", "") == _host() and not pid_alive(pid):
        return None  # left behind by a program that stopped without closing the project
    return lock


def acquire(project_dir: str, app: str, force: bool = False) -> None:
    """Mark the project as open in this process (``app``: a key of APPS). Raises ProjectLocked if
    another live program has it open, unless ``force``."""
    if not force:
        other = holder(project_dir)
        if other is not None:
            raise ProjectLocked(other)
    data = {"pid": os.getpid(), "host": _host(), "app": app, "since": time.time()}
    path = lock_path(project_dir)
    tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex[:6])
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def release(project_dir: str) -> None:
    """Remove this process's lock (another program's is left alone)."""
    lock = read(project_dir)
    if lock is not None and is_ours(lock):
        try:
            os.remove(lock_path(project_dir))
        except OSError:
            pass


def describe(lock: Dict[str, Any]) -> str:
    """"the CAD Copilot desktop app (process 1234, since 14:05)"."""
    app = APPS.get(str(lock.get("app")), "another program")
    parts = []
    if lock.get("pid"):
        parts.append("process %s" % lock["pid"])
    if lock.get("host") and lock.get("host") != _host():
        parts.append("on %s" % lock["host"])
    try:
        parts.append("since %s" % time.strftime("%H:%M", time.localtime(float(lock["since"]))))
    except (KeyError, TypeError, ValueError):
        pass
    return "%s (%s)" % (app, ", ".join(parts)) if parts else app
