"""Which program has a project open: the desktop app (web service) or FreeCAD (the add-on), never both."""

import json
import os
import socket
import subprocess
import sys
import time

import pytest

from cad_copilot.web import project_lock
import test_web
from test_web import new_project

web = test_web.web  # the fixture


def other_lock(folder, app="desktop", pid=None, host=None):
    with open(project_lock.lock_path(folder), "w") as fh:
        json.dump({"pid": pid or os.getppid(), "host": host or socket.gethostname(), "app": app,
                   "since": time.time()}, fh)


def dead_pid():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def test_acquire_and_release(tmp_path):
    folder = str(tmp_path)
    assert project_lock.holder(folder) is None
    project_lock.acquire(folder, "freecad")
    lock = project_lock.read(folder)
    assert lock["pid"] == os.getpid() and lock["app"] == "freecad" and project_lock.is_ours(lock)
    assert project_lock.holder(folder) is None  # our own lock does not stop us
    project_lock.acquire(folder, "freecad")  # again: fine
    project_lock.release(folder)
    assert not os.path.exists(project_lock.lock_path(folder))
    project_lock.release(folder)  # nothing to release


def test_another_program_holds_it(tmp_path):
    folder = str(tmp_path)
    other_lock(folder)
    assert project_lock.holder(folder)["app"] == "desktop"
    with pytest.raises(project_lock.ProjectLocked) as info:
        project_lock.acquire(folder, "freecad")
    assert str(info.value).startswith("This project is open in the CAD Copilot desktop app (process %d, since "
                                      % os.getppid())
    project_lock.release(folder)  # not ours: left alone
    assert project_lock.read(folder)["app"] == "desktop"
    project_lock.acquire(folder, "freecad", force=True)  # "Open anyway"
    assert project_lock.read(folder)["pid"] == os.getpid()


def test_stale_and_foreign_locks(tmp_path):
    folder = str(tmp_path)
    other_lock(folder, pid=dead_pid())
    assert project_lock.holder(folder) is None  # the program stopped without closing the project
    project_lock.acquire(folder, "desktop")
    other_lock(folder, pid=1, host="another-computer")  # on a shared folder: cannot be checked
    assert project_lock.holder(folder)["host"] == "another-computer"
    assert "on another-computer" in project_lock.describe(project_lock.read(folder))
    with open(project_lock.lock_path(folder), "w") as fh:
        fh.write("{broken")
    assert project_lock.holder(folder) is None


def test_pid_alive():
    assert project_lock.pid_alive(os.getpid())
    assert not project_lock.pid_alive(dead_pid())
    assert not project_lock.pid_alive(0)


def test_service_waits_for_freecad(web):  # noqa: F811 - the fixture
    c = web.client
    pid = new_project(c)
    folder = web.store.project_dir(pid)
    other_lock(folder, app="freecad")
    status, data = c.json("GET", "/api/projects/%s/tree" % pid)
    assert status == 423 and data["error"].startswith("This project is open in FreeCAD (the CAD Copilot add-on)")
    assert project_lock.read(folder)["app"] == "freecad"  # untouched
    os.remove(project_lock.lock_path(folder))
    assert c.json("GET", "/api/projects/%s/tree" % pid)[0] == 200
    lock = project_lock.read(folder)
    assert lock["app"] == "web" and lock["pid"] == os.getpid()
    # FreeCAD now sees the project as open in the web server until the service stops
    web.service.shutdown()
    assert project_lock.read(folder) is None
