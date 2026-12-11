"""The desktop app with a real FreeCAD as its engine: the launcher finds FreeCAD, starts it in the
background, the interface answers, and Quit stops both."""

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

from conftest import ROOT

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def launcher(tmp_path, *more):
    env = dict(os.environ, PYTHONPATH=ROOT, PYTHONUNBUFFERED="1", CAD_COPILOT_CACHE=str(tmp_path / "cache"))
    for name in ("CAD_COPILOT_ARGS", "CAD_COPILOT_CONFIG", "CAD_COPILOT_DATA"):
        env.pop(name, None)
    argv = [sys.executable, "-m", "cad_copilot", "--config", str(tmp_path / "config.json"),
            "--data", str(tmp_path / "projects")] + list(more)
    return subprocess.Popen(argv, env=env, cwd=str(tmp_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True)


def request(method, url, cookie="", body=None):
    headers = {"Cookie": cookie, "X-CAD-Copilot": "1", "Content-Type": "application/json"}
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with OPENER.open(req, timeout=60) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def test_check_finds_freecad_and_starts_it(tmp_path, App):
    proc = launcher(tmp_path, "--check")
    out, _ = proc.communicate(timeout=300)
    assert proc.returncode == 0, out
    version = ".".join(App.Version()[:3])
    assert re.search(r"works: FreeCAD %s \(.+\), found " % re.escape(version), out), out
    assert not os.path.exists(str(tmp_path / "projects" / ".app" / "instance.json"))


def test_app_runs_freecad_in_the_background(tmp_path, App):
    proc = launcher(tmp_path, "--window", "none")
    lines = []
    try:
        url = None
        deadline = time.monotonic() + 300
        while url is None:
            line = proc.stdout.readline()
            assert line and time.monotonic() < deadline, "the app did not start:\n" + "".join(lines)
            lines.append(line)
            found = re.match(r"Open (http://127\.0\.0\.1:\d+/login\?token=\S+)", line)
            url = found.group(1) if found else None
        base = url.split("/login")[0]

        # without the session token there is nothing to see
        assert request("GET", base + "/api/info")[0] == 401
        status, headers, _ = request("GET", url)
        assert status == 200
        cookie = headers["Set-Cookie"].split(";")[0]

        status, _, raw = request("GET", base + "/api/info", cookie)
        info = json.loads(raw)
        assert status == 200 and info["desktop"] is True and info["settings_writable"] is True
        assert info["freecad"] == ".".join(App.Version()[:3])

        # the app owns its settings: saved from the page, written to the app's own file
        settings = json.loads(request("GET", base + "/api/settings", cookie)[2])
        assert settings["path"] == str(tmp_path / "config.json") and settings["writable"]
        status, _, raw = request("PUT", base + "/api/settings", cookie, {"max_steps": 17})
        assert status == 200, raw
        assert json.load(open(str(tmp_path / "config.json")))["max_steps"] == 17

        # the engine does CAD work: a project gets a FreeCAD document
        status, _, raw = request("POST", base + "/api/projects", cookie, {"name": "Bracket"})
        assert status == 201, raw
        project = json.loads(raw)
        status, _, raw = request("GET", base + "/api/projects/%s" % project["id"], cookie)
        assert status == 200 and json.loads(raw)["name"] == "Bracket"

        assert request("POST", base + "/api/quit", cookie, {})[0] == 200
        assert proc.wait(timeout=60) == 0, "".join(lines) + proc.stdout.read()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    folder = tmp_path / "projects" / ".app"
    assert not (folder / "instance.json").exists() and not (folder / "open.html").exists()
    assert (tmp_path / "cache" / "freecad.json").exists()  # the FreeCAD that worked is tried first next time
    assert not (folder / "freecad.json").exists()  # remembered in the user's cache, not in the projects folder
    assert (tmp_path / "projects" / project["id"]).is_dir()


def test_serve_always_needs_the_session_token(tmp_path, App):
    """`cad-copilot serve` makes a session token for each start: other users of the computer cannot
    use the copilot or change its settings (such as the Python approval prompt) through the port."""
    env = dict(os.environ, PYTHONPATH=ROOT, PYTHONUNBUFFERED="1")
    for name in ("CAD_COPILOT_ARGS", "CAD_COPILOT_CONFIG", "CAD_COPILOT_DATA", "CAD_COPILOT_TOKEN"):
        env.pop(name, None)
    argv = [sys.executable, "-m", "cad_copilot", "--config", str(tmp_path / "config.json"), "serve",
            "--port", "0", "--data", str(tmp_path / "projects")]
    proc = subprocess.Popen(argv, env=env, cwd=str(tmp_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True)
    lines = []
    try:
        url = None
        deadline = time.monotonic() + 300
        while url is None:
            line = proc.stdout.readline()
            assert line and time.monotonic() < deadline, "the server did not start:\n" + "".join(lines)
            lines.append(line)
            found = re.match(r"Open (http://localhost:\d+/login\?token=(\S+))", line)
            url = found.group(1) if found else None
        assert len(found.group(2)) >= 32
        base = url.split("/login")[0]

        assert request("GET", base + "/api/settings")[0] == 401
        assert request("PUT", base + "/api/settings", "", {"auto_approve_python": True})[0] == 401
        status, headers, _ = request("GET", url)
        assert status == 200
        cookie = headers["Set-Cookie"].split(";")[0]
        assert request("GET", base + "/api/info", cookie)[0] == 200
        # even signed in, the page cannot switch the approval prompt off
        status, _, raw = request("PUT", base + "/api/settings", cookie, {"auto_approve_python": True})
        assert status == 403 and b"settings file" in raw
        assert request("PUT", base + "/api/settings", cookie, {"max_steps": 9})[0] == 200
        assert not json.load(open(str(tmp_path / "config.json"))).get("auto_approve_python")
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
