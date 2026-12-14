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


def engine_pids(launcher_pid):
    """The launcher's child processes (Linux), i.e. its engine."""
    pids = set()
    try:
        for tid in os.listdir("/proc/%d/task" % launcher_pid):
            with open("/proc/%d/task/%s/children" % (launcher_pid, tid)) as fh:
                pids.update(int(p) for p in fh.read().split())
    except OSError:
        pass
    return pids


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    try:
        with open("/proc/%d/stat" % pid) as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


def test_a_hung_freecad_is_ended_by_stop_and_by_quit(tmp_path, App, monkeypatch):
    """FreeCAD stuck in an operation holds Python's lock, so the engine answers nothing, not even
    Stop. The page then asks the app, which ends the engine and starts a fresh one; the stuck tool
    shows as not finished. Quit also ends a stuck engine, and answers only once it is gone."""
    import scripted_model

    # the model asks for code that never ends and never lets go of the lock, like a boolean that spins
    hang = ("", [scripted_model.call("run_python", code="sum(range(1 << 62))", description="spin")])
    monkeypatch.setitem(scripted_model.SCRIPTS, "hang", ("Hang the engine", [hang, hang, ("Done.", [])]))
    with scripted_model.ScriptedModelServer() as model:
        config = model.write_config(str(tmp_path / "config.json"))
        settings = json.load(open(config))
        settings["auto_approve_python"] = True
        json.dump(settings, open(config, "w"))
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
            cookie = request("GET", url)[1]["Set-Cookie"].split(";")[0]
            info = json.loads(request("GET", base + "/api/info", cookie)[2])
            control = info["control"]

            def ask_app(action):
                req = urllib.request.Request("%s/%s" % (control["url"], action), data=control["key"].encode(),
                                             method="POST")
                with OPENER.open(req, timeout=60) as r:
                    return r.status

            def hangs():
                try:
                    with OPENER.open(urllib.request.Request(base + "/api/info", headers={"Cookie": cookie}),
                                     timeout=1):
                        return False
                except OSError:
                    return True

            def wait_for(condition, timeout=120):
                deadline = time.monotonic() + timeout
                while not condition():
                    assert time.monotonic() < deadline, "timed out:\n" + "".join(lines)
                    time.sleep(0.2)

            status, _, raw = request("POST", base + "/api/projects", cookie, {"name": "Stuck"})
            pid = json.loads(raw)["id"]
            chat = base + "/api/projects/%s/chat" % pid
            assert request("POST", chat, cookie, {"message": "Hang the engine, please"})[0] == 202
            wait_for(hangs, 60)
            first = engine_pids(proc.pid)
            assert first or not os.path.isdir("/proc")

            # Stop: the page's grace period is over; the app ends the engine and starts a fresh one
            started = time.monotonic()
            assert ask_app("restart") == 200
            assert time.monotonic() - started < 15
            assert all(gone(p) for p in first)
            wait_for(lambda: not hangs())  # the fresh engine, on the same address and session
            project = json.loads(request("GET", base + "/api/projects/" + pid, cookie)[2])
            tool = [e for e in project["transcript"] if e["kind"] == "tool"]
            assert [(t["name"], t["state"]) for t in tool] == [("run_python", "error")]
            assert "the CAD engine stopped while this tool was running" in tool[0]["result"]
            assert project["turn"] is None

            # Quit while it hangs again: answered once the engine is gone, and the app ends
            assert request("POST", chat, cookie, {"message": "Try once more"})[0] == 202
            wait_for(hangs, 60)
            second = engine_pids(proc.pid)
            assert second or not os.path.isdir("/proc")
            started = time.monotonic()
            assert ask_app("quit") == 200
            assert time.monotonic() - started < 20
            assert all(gone(p) for p in second)
            assert proc.wait(timeout=60) == 0, "".join(lines) + proc.stdout.read()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    out = "".join(lines) + (proc.stdout.read() or "")
    assert "did not stop when asked and was ended; starting it again" in out, out
