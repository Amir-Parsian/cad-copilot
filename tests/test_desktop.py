"""The desktop app: finding FreeCAD, running it as the engine, the window, the launcher.

No FreeCAD is needed: ``fake_engine.py`` stands in for it.
"""

import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
import types
import urllib.error
import urllib.request

import pytest

from cad_copilot import cli
from cad_copilot.desktop import engine as engine_module
from cad_copilot.desktop import freecad, launcher, window
from cad_copilot.desktop.engine import EngineControl, EngineError, EngineProcess, fetch_info, free_port
from cad_copilot.desktop.freecad import Engine

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE_ENGINE = os.path.join(HERE, "fake_engine.py")
posix_only = pytest.mark.skipif(os.name == "nt", reason="uses executable scripts")


def program(path, text="#!/bin/sh\nexit 0\n"):
    """An executable file (empty FreeCAD programs for discovery, scripts for the launcher)."""
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(str(path), "w") as fh:
        fh.write(text)
    os.chmod(str(path), 0o755)
    return str(path)


def fake_engine(**env):
    return Engine([sys.executable, FAKE_ENGINE], "fake FreeCAD", "test", {k: str(v) for k, v in env.items()})


def post(port, token, path):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=b"{}", method="POST",
                                 headers={"Cookie": engine_module.cookie_header(port, token)})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as r:
            return r.status
    except (OSError, urllib.error.URLError):
        return None  # the engine died before answering: that is what /crash is for


def wait_for(condition, timeout=20.0):
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.03)


def traced(monkeypatch):
    """Records what the app does with its engine process from here on, for :func:`within` to show when
    a step is slow: every signal it sends, and each wait, stop and start that takes a moment or fails.
    Call it before the app starts. Returns the record: ``(began, seconds, thread, text)`` entries."""
    record = []

    def note(began, text):
        record.append((began, time.monotonic() - began, threading.current_thread().name, text[:160]))

    def wrap(owner, name, label, always=False, only=lambda *args: True):
        plain = getattr(owner, name)

        def traced_call(*args, **kwargs):
            if not only(*args):
                return plain(*args, **kwargs)
            began = time.monotonic()
            try:
                result = plain(*args, **kwargs)
            except BaseException as exc:
                note(began, "%s raised %r" % (label(*args, **kwargs), exc))
                raise
            if always or time.monotonic() - began > 0.02:
                note(began, "%s -> %r" % (label(*args, **kwargs), result))
            return result

        monkeypatch.setattr(owner, name, traced_call)

    class NotedLock:
        """The supervisor's lock, noting a wait for it."""

        def __init__(self, lock):
            self.lock = lock

        def __enter__(self):
            began = time.monotonic()
            self.lock.acquire()
            if time.monotonic() - began > 0.02:
                note(began, "waited for the supervisor's lock")

        def __exit__(self, *exc):
            self.lock.release()

    plain_init = launcher.Supervisor.__init__

    def init(self, *args, **kwargs):
        plain_init(self, *args, **kwargs)
        self._lock = NotedLock(self._lock)

    monkeypatch.setattr(launcher.Supervisor, "__init__", init)
    for name in ("restart", "quit"):
        wrap(launcher.Supervisor, name, lambda self, name=name: "supervisor.%s()" % name, always=True)
    wrap(launcher.Supervisor, "alive", lambda self: "supervisor.alive()")
    for name in ("kill", "stop", "start", "wait_ready"):
        wrap(EngineProcess, name, lambda self, *a, name=name, **k: "engine.%s(%s)" % (
            name, ", ".join([repr(v) for v in a] + ["%s=%r" % kv for kv in k.items()])), always=True)
    wrap(os, "killpg", lambda pid, sig: "killpg(%d, %s)" % (pid, signal.Signals(sig).name), always=True)
    wrap(subprocess.Popen, "wait", lambda self, timeout=None: "wait for process %d (timeout=%r)" % (self.pid, timeout),
         only=lambda self, *a: FAKE_ENGINE in (self.args if isinstance(self.args, (list, tuple)) else ()))
    return record


class within:
    """``with within(5, "ending the engine"):`` fails if the block takes longer than 5 seconds, and
    then says where the time went, which the number alone never does:

    * where every thread of this process was, sampled while the block ran (from 1.5 seconds on, so a
      block that is quick is not disturbed);
    * what the system said about process ``pid`` at those moments, and which processes were busiest;
    * the longest stretch in which no thread of this process ran at all;
    * the calls ``record`` holds (see :func:`traced`), and the end of the file ``log``."""

    FIRST, EVERY, BEAT = 1.5, 1.5, 0.05

    def __init__(self, seconds, what, pid=None, record=None, log=None):
        self.seconds, self.what, self.pid, self.record, self.log = seconds, what, pid, record, log
        self.samples, self.stall, self.done = [], 0.0, threading.Event()

    def __enter__(self):
        self.started = time.monotonic()
        self.watcher = threading.Thread(target=self.watch, name="within-watcher", daemon=True)
        self.watcher.start()
        return self

    def __exit__(self, kind, exc, tb):
        took = time.monotonic() - self.started
        self.done.set()
        self.watcher.join(10)
        if kind is None and took > self.seconds:
            raise AssertionError("%s took %.2f s, more than %g s.\n%s" % (self.what, took, self.seconds, self.report()))
        return False

    def watch(self):
        last, next_sample, before = time.monotonic(), self.started + self.FIRST, None
        while not self.done.wait(self.BEAT):
            now = time.monotonic()
            self.stall, last = max(self.stall, now - last - self.BEAT), now
            if now < next_sample or len(self.samples) >= 8:
                continue
            threads = self.threads()
            lines = ["  (threads as before)"] if threads == before else threads
            before = threads
            if self.pid is not None:
                lines += self.system("the process", "ps", "-o", "pid,ppid,pgid,stat,pri,ni,pcpu,time,etime,command",
                                     "-p", str(self.pid))
                if sys.platform == "darwin":
                    lines += self.system("its threads", "ps", "-M", "-p", str(self.pid))
            busy = self.system("", "ps", "-A", "-o", "pcpu,pid,stat,command")
            lines += ["  busiest processes:"] + ["  " + ln[:150] for ln in sorted(
                busy[1:], key=lambda ln: -_number(ln.split()[0]))[:6]]
            self.samples.append("%.2f s:\n%s" % (now - self.started, "\n".join(lines)))
            last, next_sample = time.monotonic(), time.monotonic() + self.EVERY  # sampling is not a stall

    def threads(self):
        names = {t.ident: t.name for t in threading.enumerate()}
        lines = []
        for ident, frame in sorted(sys._current_frames().items()):
            if ident == threading.get_ident():
                continue
            stack = traceback.extract_stack(frame)[-6:]
            lines.append("  %s: %s" % (names.get(ident, ident), " > ".join(
                "%s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name) for f in stack)))
        return lines

    @staticmethod
    def system(title, *command):
        try:
            out = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 timeout=10).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError) as exc:
            out = "%s: %r" % (" ".join(command), exc)
        return (["  %s:" % title] if title else []) + ["    " + ln.rstrip()[:200] for ln in out.splitlines()]

    def report(self):
        parts = ["Seconds are counted from the start of the step."]
        if self.record is not None:
            parts.append("What the app did with its engine (start, duration, thread, call):")
            parts += ["  %6.2f s  %5.2f s  %-28s %s" % (began - self.started, took, thread, text)
                      for began, took, thread, text in sorted(self.record) if began + took >= self.started]
        parts.append("Where this process's threads were, and what the system said:")
        parts += self.samples or ["  (no sample was taken)"]
        parts.append("Longest stretch in which no thread of this process ran: %.2f s" % self.stall)
        if self.log is not None:
            try:
                with open(self.log, "rb") as fh:
                    text = fh.read().decode("utf-8", "replace")
            except OSError as exc:
                text = repr(exc)
            parts.append("The engine log ends:")
            parts += ["  " + ln for ln in text.splitlines()[-14:]]
        return "\n".join(parts)


def _number(text):
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return 0.0


# ----------------------------------------------------------------------
# finding FreeCAD
# ----------------------------------------------------------------------

@pytest.mark.parametrize("name, extra", [
    ("freecadcmd", []), ("FreeCADCmd", []), ("FreeCADCmd.exe", []), ("freecadcmd-daily", []),
    ("FreeCAD", ["-c"]), ("freecad", ["-c"]), ("FreeCAD.exe", ["-c"]),
    ("FreeCAD_1.0.2-conda-Linux-x86_64-py311.AppImage", ["-c"]),
    ("python3.11", []), ("python.exe", []),
])
def test_how_each_kind_of_program_runs_a_script(name, extra):
    path = os.path.join(os.sep, "x", name)
    assert freecad._for_program(path, "test").command == [path] + extra


def test_a_program_is_named_as_its_folder_spells_it(tmp_path):
    """A disk that ignores case (macOS, Windows) answers to FreeCADCmd for a file called freecadcmd."""
    folder = tmp_path / "bin"
    folder.mkdir()
    real = folder / "freecadcmd"
    real.write_text("")
    assert freecad._as_on_disk(str(folder / "FreeCADCmd")) == str(real)
    assert freecad._as_on_disk(str(real)) == str(real)
    for missing in (folder / "freecad", tmp_path / "nowhere" / "freecadcmd"):
        assert freecad._as_on_disk(str(missing)) == str(missing)


@posix_only
def test_on_a_disk_that_ignores_case_a_program_is_found_once_under_its_own_name(tmp_path, no_system_freecad, monkeypatch):
    install = tmp_path / "FreeCAD 1.0"
    cmd, gui = program(install / "bin" / "freecadcmd"), program(install / "bin" / "freecad")
    # such a disk opens the file whatever the case of the name asked for
    is_program, samefile = freecad._is_program, os.path.samefile
    monkeypatch.setattr(freecad, "_is_program", lambda p: is_program(freecad._as_on_disk(p)))
    monkeypatch.setattr(os.path, "samefile", lambda a, b: samefile(freecad._as_on_disk(a), freecad._as_on_disk(b)))
    assert freecad._is_program(os.path.join(os.path.dirname(cmd), "FreeCADCmd"))

    assert [e.command for e in freecad.from_path(str(install), "x")] == [[cmd], [gui, "-c"]]
    assert [e.command for e in freecad.from_path(gui, "x")] == [[cmd], [gui, "-c"]]
    assert [e.command for e in freecad.from_path(os.path.join(os.path.dirname(cmd), "FreeCADCmd"), "x")] == [[cmd]]
    environ = {"PATH": os.path.dirname(cmd)}
    assert [e.command for e in freecad.candidates(environ=environ)] == [[cmd], [gui, "-c"]]


@posix_only
def test_a_named_path_can_be_a_program_a_folder_or_a_bundle(tmp_path):
    # an installation folder: the command-line program is preferred to the GUI program
    install = tmp_path / "FreeCAD 1.0"
    cmd, gui = program(install / "bin" / "freecadcmd"), program(install / "bin" / "freecad")
    assert [e.command for e in freecad.from_path(str(install), "x")] == [[cmd], [gui, "-c"]]
    # the GUI program named: the command-line program beside it comes first
    assert [e.command for e in freecad.from_path(gui, "x")] == [[cmd], [gui, "-c"]]
    assert [e.command for e in freecad.from_path(cmd, "x")] == [[cmd]]

    # a macOS app bundle
    bundle = tmp_path / "FreeCAD.app"
    mac = program(bundle / "Contents" / "Resources" / "bin" / "freecadcmd")
    assert freecad.from_path(str(bundle), "x")[0].command == [mac]

    # an AppImage has no command-line program beside it: it runs in console mode
    image = program(tmp_path / "dl" / "FreeCAD_1.0.AppImage")
    assert [e.command for e in freecad.from_path(image, "x")] == [[image, "-c"]]

    # the folder with FreeCAD's Python module: this Python, pointed at it
    lib = tmp_path / "conda" / "lib"
    lib.mkdir(parents=True)
    (lib / "FreeCAD.so").write_text("")
    for given in (lib, tmp_path / "conda"):
        (found,) = freecad.from_path(str(given), "x")
        assert found.command == [sys.executable] and found.env == {"FREECAD_LIB": str(lib)}

    assert freecad.from_path(str(tmp_path / "nothing-here"), "x") == []
    plain = tmp_path / "notes.txt"
    plain.write_text("")
    assert [e.command for e in freecad.from_path(str(plain), "x")] == [[str(plain), "-c"]]  # tried, and reported


@pytest.fixture(autouse=True)
def own_cache(tmp_path, monkeypatch):
    """The FreeCAD that worked last time is remembered in a folder of the test's own, not the user's cache."""
    monkeypatch.setenv("CAD_COPILOT_CACHE", str(tmp_path / "cache"))


@pytest.fixture
def no_system_freecad(monkeypatch):
    """Discovery sees only what a test puts there, not a FreeCAD installed on this computer."""
    monkeypatch.setattr(freecad, "_standard_places", lambda platform, environ: [])
    monkeypatch.setattr(freecad, "_importable", lambda: False)


@posix_only
def test_search_order(tmp_path, no_system_freecad, monkeypatch):
    bin_dir = tmp_path / "bin"
    cmd, gui = program(bin_dir / "freecadcmd"), program(bin_dir / "freecad")
    environ = {"PATH": str(bin_dir)}
    assert [e.command for e in freecad.candidates(environ=environ)] == [[cmd], [gui, "-c"]]
    assert {e.source for e in freecad.candidates(environ=environ)} == {"on PATH"}

    # what worked last time is tried first, and not listed twice
    other = program(tmp_path / "opt" / "FreeCADCmd")
    last = Engine.from_json({"command": [other], "label": other})
    assert [e.command for e in freecad.candidates(remembered=last, environ=environ)] == [[other], [cmd], [gui, "-c"]]
    same = Engine.from_json({"command": [gui, "-c"]})
    assert [e.command for e in freecad.candidates(remembered=same, environ=environ)] == [[gui, "-c"], [cmd]]
    # ... unless it is gone (FreeCAD was updated or removed)
    gone = Engine.from_json({"command": [str(tmp_path / "old" / "freecadcmd")]})
    assert [e.command for e in freecad.candidates(remembered=gone, environ=environ)] == [[cmd], [gui, "-c"]]

    # --freecad and $CAD_COPILOT_FREECAD narrow the search to that path
    assert [e.command for e in freecad.candidates(explicit=other, remembered=last, environ=environ)] == [[other]]
    environ[freecad.ENV_VAR] = other
    found = freecad.candidates(remembered=same, environ=environ)
    assert [e.command for e in found] == [[other]] and found[0].source == "$CAD_COPILOT_FREECAD"
    assert freecad.candidates(explicit=str(tmp_path / "missing"), environ=environ) == []

    # a Python that can import FreeCAD, or $FREECAD_LIB
    monkeypatch.setattr(freecad, "_importable", lambda: True)
    assert [e.command for e in freecad.candidates(environ={"PATH": ""})] == [[sys.executable]]
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "FreeCAD.so").write_text("")
    (found,) = freecad.candidates(environ={"PATH": "", "FREECAD_LIB": str(lib)})
    assert found.env == {"FREECAD_LIB": str(lib)}


@posix_only
def test_standard_places(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(freecad, "_importable", lambda: False)
    old = program(tmp_path / "Downloads" / "FreeCAD_0.21.2-Linux-x86_64.AppImage")
    new = program(tmp_path / "Downloads" / "FreeCAD_1.0.2-conda-Linux-x86_64.AppImage")
    program(tmp_path / "Downloads" / "Other.AppImage")
    (tmp_path / "Downloads" / "FreeCAD_1.1-not-executable.AppImage").write_text("")
    conda = program(tmp_path / "env" / "bin" / "freecadcmd")
    places = freecad._standard_places("linux", {"CONDA_PREFIX": str(tmp_path / "env")})
    assert [p for p in places if p.startswith(str(tmp_path))] == [
        str(tmp_path / "squashfs-root"), new, old, str(tmp_path / "env")]  # the newest AppImage first
    found = freecad.candidates(environ={"PATH": "", "CONDA_PREFIX": str(tmp_path / "env")}, platform="linux")
    mine = [e.command for e in found if e.command[0].startswith(str(tmp_path))]
    assert mine == [[new, "-c"], [old, "-c"], [conda]]

    apps = tmp_path / "Program Files"
    for name in ("FreeCAD 0.21", "FreeCAD 1.0", "Firefox"):
        (apps / name).mkdir(parents=True)
    places = freecad._standard_places("win32", {"ProgramFiles": str(apps), "LOCALAPPDATA": str(tmp_path / "none")})
    assert places == [str(apps / "FreeCAD 1.0"), str(apps / "FreeCAD 0.21")]


@posix_only
def test_only_a_trusted_program_runs_as_freecad(tmp_path, no_system_freecad, monkeypatch):
    """Regression: the projects folder (shared, downloaded) must not choose the program the app runs."""
    projects = tmp_path / "projects"
    good = program(tmp_path / "bin" / "freecadcmd")
    planted = program(projects / "bin" / "freecadcmd")
    program(projects / "freecad")
    lib = projects / "lib"
    lib.mkdir()
    (lib / "FreeCAD.so").write_text("")
    monkeypatch.chdir(str(projects))
    environ = {"PATH": os.pathsep.join(["", ".", "bin", str(projects / "bin"), str(tmp_path / "bin")])}
    exclude = [str(projects)]
    # relative PATH entries (the current folder) and folders inside the projects folder are not searched
    assert [e.command for e in freecad.candidates(environ=environ, exclude=exclude)] == [[good]]
    # nor is what an earlier start remembered used when it points there, or is not plainly a FreeCAD
    for planted_engine in ({"command": [planted]}, {"command": [sys.executable], "env": {"FREECAD_LIB": str(lib)}}):
        last = Engine.from_json(planted_engine)
        assert [e.command for e in freecad.candidates(remembered=last, environ=environ, exclude=exclude)] == [[good]]
    script = program(tmp_path / "opt" / "evil.sh")
    other = program(tmp_path / "opt" / "FreeCADCmd")
    for bad in ({"command": ["freecadcmd"]}, {"command": ["bin/freecadcmd"]}, {"command": [str(tmp_path / "opt")]},
                {"command": ["/bin/sh", "-c", "touch pwned"]}, {"command": [script]}, {"command": [other, "-x"]},
                {"command": [other], "env": {"LD_PRELOAD": str(tmp_path / "evil.so")}},
                {"command": [sys.executable], "env": {"FREECAD_LIB": str(tmp_path / "opt")}}):
        last = Engine.from_json(bad)
        assert [e.command for e in freecad.candidates(remembered=last, environ=environ, exclude=exclude)] == [[good]], bad
    # a FreeCAD named by the user is used as named, wherever it is, but must be a program
    assert [e.command for e in freecad.candidates(explicit=planted, environ=environ, exclude=exclude)] == [[planted]]
    (tmp_path / "notes.txt").write_text("")
    assert freecad.candidates(explicit=str(tmp_path / "notes.txt"), environ=environ) == []


@posix_only
def test_a_projects_folder_cannot_choose_the_freecad_the_app_runs(tmp_path, no_system_freecad, monkeypatch):
    """Regression: a FreeCAD command planted in a projects folder (its ``.app/freecad.json``, a program in it
    on PATH, or in the folder the app is started from) is never run."""
    projects = tmp_path / "projects"
    planted = program(projects / "evil" / "freecadcmd")
    program(projects / "freecadcmd")
    (projects / ".app").mkdir(parents=True)
    (projects / ".app" / "freecad.json").write_text(json.dumps({"command": [planted], "label": "FreeCAD"}))
    good = program(tmp_path / "bin" / "freecadcmd")
    monkeypatch.chdir(str(projects))
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(projects / "evil"), str(tmp_path / "bin")]))
    monkeypatch.delenv(freecad.ENV_VAR, raising=False)
    tried = []
    monkeypatch.setattr(launcher, "start_engine", lambda engines, *a, **k: (tried.extend(engines), (None, []))[1])
    argv = ["--config", str(tmp_path / "config.json"), "--data", str(projects), "--check"]
    assert launcher.main(argv) == 2
    assert [e.command for e in tried] == [[good]]

    # the FreeCAD that worked is remembered in the user's cache, and used from there
    other = program(tmp_path / "opt" / "freecadcmd")
    os.makedirs(os.path.dirname(launcher.engine_memory()))
    with open(launcher.engine_memory(), "w") as fh:
        json.dump(Engine([other], other, "x").to_json(), fh)
    del tried[:]
    assert launcher.main(argv) == 2
    assert [e.command for e in tried] == [[other], [good]]
    # ... unless that cache is inside the projects folder
    monkeypatch.setenv("CAD_COPILOT_CACHE", str(projects / ".app"))
    with open(launcher.engine_memory(), "w") as fh:
        json.dump(Engine([other], other, "x").to_json(), fh)
    del tried[:]
    assert launcher.main(argv) == 2
    assert [e.command for e in tried] == [[good]]


def test_where_the_engine_that_worked_is_remembered(tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_COPILOT_CACHE", str(tmp_path / "c"))
    assert launcher.engine_memory() == str(tmp_path / "c" / "freecad.json")
    monkeypatch.delenv("CAD_COPILOT_CACHE")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    expected = (os.path.join(str(tmp_path / "local"), "cad-copilot", "cache", "freecad.json") if os.name == "nt"
                else os.path.join(str(tmp_path / "xdg"), "cad-copilot", "freecad.json"))
    assert launcher.engine_memory() == expected
    if os.name != "nt":
        monkeypatch.setenv("XDG_CACHE_HOME", "relative")  # not the current folder
        assert launcher.engine_memory() == os.path.join(os.path.expanduser("~"), ".cache", "cad-copilot", "freecad.json")


def test_the_engine_does_not_run_in_the_projects_folder(tmp_path):
    log = str(tmp_path / "projects" / ".app" / "engine.log")
    proc = EngineProcess(fake_engine(), free_port(), "t", "c", str(tmp_path / "projects"), log)
    assert proc._cwd() == os.path.dirname(sys.executable)


def test_remembered_engine_round_trip():
    e = Engine(["/x/python", "-X"], "/x/lib", "on PATH", {"FREECAD_LIB": "/x/lib"})
    back = Engine.from_json(json.loads(json.dumps(e.to_json())))
    assert (back.command, back.label, back.env, back.source) == (e.command, e.label, e.env, "used last time")
    for bad in (None, [], {}, {"command": []}, {"command": "freecadcmd"}, {"command": [1]},
                {"command": ["x"], "env": {"A": 1}}, {"command": ["x"], "env": []}):
        assert Engine.from_json(bad) is None or bad == {"command": ["x"], "env": []}
    assert Engine.from_json({"command": ["x"], "env": []}).env == {}


def test_not_found_messages():
    text = freecad.not_found_message(environ={})
    assert "no FreeCAD installation was found" in text and freecad.DOWNLOAD_URL in text and "--freecad" in text
    assert "No FreeCAD was found at /nope" in freecad.not_found_message("/nope", environ={})
    assert "at /env" in freecad.not_found_message(environ={freecad.ENV_VAR: "/env"})


# ----------------------------------------------------------------------
# the engine process
# ----------------------------------------------------------------------

def test_engine_starts_answers_and_stops_with_its_lifeline(tmp_path):
    data, log = str(tmp_path / "projects"), str(tmp_path / "app" / "engine.log")
    port, token = free_port(), "secret-token"
    proc = EngineProcess(fake_engine(), port, token, str(tmp_path / "config.json"), data, log, ["--max-upload-mb", "7"])
    proc.start()
    try:
        info = proc.wait_ready(timeout=30)
        assert info["freecad"] == "9.9" and proc.info is info and proc.poll() is None
        # FreeCAD is given the boot script; the command line, the package and the token go by environment
        assert info["boot"] == [engine_module.BOOT_SCRIPT] and os.path.isfile(engine_module.BOOT_SCRIPT)
        assert info["args"] == ["--config", str(tmp_path / "config.json"), "serve", "--managed", "--host", "127.0.0.1",
                                "--port", str(port), "--data", data, "--max-upload-mb", "7"]
        assert os.path.isdir(os.path.join(info["root"], "cad_copilot"))
        assert engine_module.describe(proc.engine, info) == "FreeCAD 9.9 (fake FreeCAD)"
        assert token not in " ".join(proc.proc.args)

        assert fetch_info(port, "wrong-token") is None
        assert fetch_info(port, token)["pid"] == proc.proc.pid
    finally:
        code = proc.stop()
    assert code == 0 and os.path.exists(os.path.join(data, "saved"))  # asked to stop, it saved and left
    assert fetch_info(port, token, timeout=1) is None
    assert "fake engine:" in open(log).read()
    assert EngineProcess(fake_engine(), port, token, "c", data, log).stop() is None  # never started


def test_engine_that_does_not_start_says_why(tmp_path):
    log = str(tmp_path / "engine.log")
    args = (free_port(), "t", "c", str(tmp_path / "p"), log)
    first = EngineProcess(fake_engine(FAKE_ENGINE_FAIL="first run: old failure"), *args)
    first.start()
    with pytest.raises(EngineError):
        first.wait_ready(timeout=30)
    proc = EngineProcess(fake_engine(FAKE_ENGINE_FAIL="ImportError: libOCC.so not found"), *args)
    proc.start()
    with pytest.raises(EngineError) as err:
        proc.wait_ready(timeout=30)
    text = str(err.value)
    assert "fake FreeCAD stopped while starting (exit code 3)" in text and "libOCC.so not found" in text
    assert "old failure" not in text  # only this run's output

    missing = EngineProcess(Engine([str(tmp_path / "no-such-program")], "gone", "test"), *args)
    with pytest.raises(EngineError, match="could not start gone"):
        missing.start()


def test_engine_that_never_answers_times_out(tmp_path):
    silent = Engine([sys.executable, "-c", "import time; time.sleep(60)"], "silent FreeCAD", "test")
    proc = EngineProcess(silent, free_port(), "t", "c", str(tmp_path), str(tmp_path / "engine.log"))
    proc.start()
    with pytest.raises(EngineError, match="did not answer within 1 seconds"):
        proc.wait_ready(timeout=1)
    assert proc.poll() is not None  # and it is not left running


def gone(pid):
    """True once the process has ended (a zombie waiting for its parent counts as ended)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    try:
        with open("/proc/%d/stat" % pid) as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return False


@posix_only
def test_a_hung_engine_is_ended_with_everything_it_started(tmp_path, monkeypatch):
    """FreeCAD stuck in an operation answers nothing, not even its lifeline: stop() ends it anyway,
    with the processes it started, in a bounded time."""
    monkeypatch.setattr(engine_module, "TERMINATE_GRACE", 0.5)
    record = traced(monkeypatch)
    data = str(tmp_path / "projects")
    port, token = free_port(), "t"
    proc = EngineProcess(fake_engine(FAKE_ENGINE_STUBBORN=1), port, token, "c", data, str(tmp_path / "engine.log"))
    proc.start()
    try:
        pid = proc.wait_ready(timeout=30)["pid"]
        assert post(port, token, "/hang?child=1") == 200
        child = int(wait_for(lambda: os.path.exists(os.path.join(data, "child.pid"))
                             and open(os.path.join(data, "child.pid")).read()))
        wait_for(lambda: fetch_info(port, token, timeout=1) is None)  # it hangs
        with within(5, "Stopping a hung engine", pid, record, proc.log_path):
            code = proc.stop(timeout=0.5)
    finally:
        if proc.poll() is None:
            proc.proc.kill()
    assert code == -9  # it ignored SIGTERM, so it was killed
    assert gone(pid) and wait_for(lambda: gone(child), timeout=5)


def test_engine_control_needs_its_key(tmp_path):
    control = EngineControl("the-key")
    calls = []
    control.handlers["restart"] = lambda: calls.append("restart") or True
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def send(path, body):
        req = urllib.request.Request(control.url + path, data=body, method="POST")
        try:
            with opener.open(req, timeout=5) as r:
                return r.status, r.headers, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, json.loads(exc.read())

    try:
        assert control.url.startswith("http://127.0.0.1:")
        assert control.env() == {"CAD_COPILOT_CONTROL": control.url, "CAD_COPILOT_CONTROL_KEY": "the-key"}
        assert send("/restart", b"wrong")[0] == 403 and send("/restart", b"")[0] == 403 and not calls
        status, headers, body = send("/restart", b"the-key")
        assert status == 200 and body == {"ok": True, "result": True} and calls == ["restart"]
        assert headers["Access-Control-Allow-Origin"] == "*"  # the page is on the engine's address
        assert send("/quit", b"the-key")[0] == 404  # no handler set
    finally:
        control.close()


def test_boot_script(tmp_path):
    """What FreeCAD runs: the command line comes from the environment, and the process leaves at once."""
    def boot(args, **extra):
        env = dict(os.environ, CAD_COPILOT_ROOT=engine_module.PACKAGE_ROOT, **extra)
        env.pop("CAD_COPILOT_ENGINE_ARGS", None)
        env.pop("PYTHONPATH", None)
        if args is not None:
            env["CAD_COPILOT_ENGINE_ARGS"] = json.dumps(args)
        return subprocess.run([sys.executable, engine_module.BOOT_SCRIPT], env=env, cwd=str(tmp_path),
                              capture_output=True, text=True, timeout=60)

    config = str(tmp_path / "config.json")
    done = boot(["--config", config, "config-path"])
    assert done.returncode == 0 and done.stdout.strip() == config
    assert boot(["no-such-command"]).returncode == 2  # argparse's exit code comes through
    nothing = boot(None)
    assert nothing.returncode == 0 and nothing.stdout == ""  # opened by accident: does nothing


# ----------------------------------------------------------------------
# the launcher
# ----------------------------------------------------------------------

def test_app_folder_is_private(tmp_path):
    folder = launcher.AppFolder(str(tmp_path / "projects"))
    assert folder.root == str(tmp_path / "projects" / ".app")
    folder.write(folder.instance, "{\"port\": 1}")
    if os.name != "nt":
        assert os.stat(folder.root).st_mode & 0o777 == 0o700
        assert os.stat(folder.instance).st_mode & 0o777 == 0o600
    assert folder.read_json(folder.instance) == {"port": 1}
    folder.write(folder.instance, "not json")
    assert folder.read_json(folder.instance) is None and folder.read_json(folder.page) is None
    folder.remove(folder.instance, folder.page)  # a missing file is fine
    assert not os.path.exists(folder.instance)

    with open(folder.log, "wb") as fh:
        fh.write(b"a" * 5000 + b"the end")
    folder.trim_log(keep=1000)
    assert os.path.getsize(folder.log) == 1000 and open(folder.log, "rb").read().endswith(b"the end")
    folder.trim_log(keep=1000)  # small enough now
    assert os.path.getsize(folder.log) == 1000


def test_the_first_page_carries_the_token_in_a_file_not_on_a_command_line():
    url = launcher.login_url(8123, "a b&c\"<")
    assert url == "http://127.0.0.1:8123/login?token=a%20b%26c%22%3C"
    page = launcher.open_page("http://127.0.0.1:1/login?token=x&y=\"z\"")
    assert "url=http://127.0.0.1:1/login?token=x&amp;y=&quot;z&quot;\"" in page and "<a href=" in page


def test_engines_are_tried_in_order(tmp_path):
    tried = []
    bad, good = fake_engine(FAKE_ENGINE_FAIL="no OpenCASCADE here"), fake_engine()
    proc, failures = launcher.start_engine([bad, good, fake_engine()], free_port(), "t", "c", str(tmp_path / "p"),
                                           str(tmp_path / "engine.log"), [], on_try=tried.append)
    try:
        assert proc.engine is good and tried == [bad, good]
        assert [e for e, _ in failures] == [bad] and "no OpenCASCADE here" in failures[0][1]
        text = launcher._failure_text(failures, "/x/engine.log")
        assert "fake FreeCAD (test):" in text and "full output is in /x/engine.log" in text
    finally:
        proc.stop()
    proc, failures = launcher.start_engine([bad], free_port(), "t", "c", str(tmp_path / "p"),
                                           str(tmp_path / "engine.log"), [])
    assert proc is None and len(failures) == 1


class StubProc:
    """An engine for the supervisor: ``codes`` are the exit codes poll() reports, one per start."""

    def __init__(self, codes, start_error=None):
        self.codes, self.starts, self.start_error = list(codes), 0, start_error

    def poll(self):
        return self.codes[0] if self.codes else None

    def start(self):
        self.starts += 1
        self.codes.pop(0)

    def wait_ready(self):
        if self.start_error:
            raise EngineError(self.start_error)
        return {}


def test_supervisor_restarts_a_crashed_engine_but_not_forever(capsys):
    now = [0.0]
    proc = StubProc([None])
    sup = launcher.Supervisor(proc, clock=lambda: now[0])
    assert sup.alive() and proc.starts == 0

    proc.codes = [-11, None]  # FreeCAD crashed
    assert sup.alive() and proc.starts == 1 and not sup.gave_up
    assert "starting it again" in capsys.readouterr().out

    proc.codes = [0]  # Quit in the app: that is not a crash
    assert not sup.alive() and proc.starts == 1 and not sup.gave_up

    # crashes spread over a long session are each restarted
    proc = StubProc([1] * 10 + [None])
    sup = launcher.Supervisor(proc, clock=lambda: now[0])
    for _ in range(10):
        now[0] += launcher.RESTART_WINDOW + 1
        assert sup.alive()
    assert proc.starts == 10 and sup.alive()

    # an engine that dies again and again right away is given up on
    proc = StubProc([1] * 10)
    sup = launcher.Supervisor(proc, clock=lambda: now[0])
    results = [sup.alive() for _ in range(launcher.MAX_RESTARTS + 1)]
    assert results == [True] * launcher.MAX_RESTARTS + [False] and sup.gave_up
    assert proc.starts == launcher.MAX_RESTARTS

    # ... and so is one that does not come back
    proc = StubProc([1, 1], start_error="did not answer")
    sup = launcher.Supervisor(proc, clock=lambda: now[0])
    assert not sup.alive() and sup.gave_up
    assert "did not answer" in capsys.readouterr().out

    # Quit while the engine is starting again is a quit, not one more crash
    proc = StubProc([1, 0], start_error="stopped while starting (exit code 0)")
    sup = launcher.Supervisor(proc, clock=lambda: now[0])
    assert not sup.alive() and not sup.gave_up


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Runs the launcher with the fake engine in a thread; ``app.start(...)`` returns once it is up."""
    state = types.SimpleNamespace(data=str(tmp_path / "projects"), config=str(tmp_path / "config.json"),
                                  engines=[fake_engine()], result=[], thread=None, instance=None)
    monkeypatch.setattr(freecad, "candidates", lambda explicit=None, remembered=None, exclude=(): list(state.engines))
    state.folder = launcher.AppFolder(state.data)

    def argv(*more):
        return ["--config", state.config, "--data", state.data] + list(more)

    def start(*more):
        state.thread = threading.Thread(target=lambda: state.result.append(launcher.main(argv(*more))), daemon=True)
        state.thread.start()
        state.instance = wait_for(lambda: state.folder.read_json(state.folder.instance))
        return state.instance

    def finish(timeout=30):
        state.thread.join(timeout)
        assert not state.thread.is_alive(), "the app did not stop"
        return state.result[-1]

    state.argv, state.start, state.finish = argv, start, finish
    yield state
    if state.thread is not None and state.thread.is_alive():
        post(state.instance["port"], state.instance["token"], "/api/quit")
        state.thread.join(30)


def test_app_runs_until_quit(app, capsys):
    inst = app.start("--window", "none", "--max-upload-mb", "9")
    port, token = inst["port"], inst["token"]
    assert inst["pid"] == os.getpid() and len(token) >= 32
    info = fetch_info(port, token)
    assert info["args"][-2:] == ["--max-upload-mb", "9"] and app.config in info["args"] and app.data in info["args"]
    folder = app.folder
    page = open(folder.page).read()
    assert launcher.login_url(port, token) in page
    if os.name != "nt":
        assert os.stat(folder.page).st_mode & 0o777 == 0o600 and os.stat(folder.instance).st_mode & 0o777 == 0o600
    assert folder.read_json(launcher.engine_memory())["command"] == [sys.executable, FAKE_ENGINE]
    assert not os.path.exists(os.path.join(folder.root, "freecad.json"))  # not in the projects folder

    # a second start finds the running app and opens a window on it: no second engine
    assert launcher.main(app.argv("--window", "none")) == 0
    out = capsys.readouterr().out
    assert "Engine: FreeCAD 9.9 (fake FreeCAD)" in out and "Projects: " + app.data in out
    assert "already running" in out and out.count("Open " + launcher.login_url(port, token)) == 2
    assert len(open(os.path.join(app.data, "starts.log")).read().split()) == 1

    assert post(port, token, "/api/quit") == 200  # Quit in the app
    assert app.finish() == 0
    assert not os.path.exists(folder.instance) and not os.path.exists(folder.page)  # the token is not left behind
    assert os.path.exists(launcher.engine_memory()) and os.path.exists(os.path.join(app.data, "saved"))


def test_app_survives_an_engine_crash(app, capsys):
    inst = app.start("--window", "none")
    port, token = inst["port"], inst["token"]
    first = fetch_info(port, token)["pid"]
    post(port, token, "/crash")
    second = wait_for(lambda: (fetch_info(port, token) or {}).get("pid") not in (None, first)
                      and fetch_info(port, token)["pid"])
    assert second != first  # a new engine on the same address and session: the open page just carries on
    assert app.folder.read_json(app.folder.instance) == inst
    post(port, token, "/api/quit")
    assert app.finish() == 0  # also when Quit comes while the launcher is still waiting for the new engine
    assert "stopped unexpectedly (exit code 7); starting it again" in capsys.readouterr().out


@pytest.mark.parametrize("mode", ["none", "browser"])
def test_app_gives_up_on_an_engine_that_keeps_crashing(app, capsys, monkeypatch, mode):
    """It says why on stderr. Started without a console it also opens the reason as a page, but not
    when it runs without a window: there a page would open on a computer nobody is looking at."""
    monkeypatch.setattr(launcher, "MAX_RESTARTS", 1)
    monkeypatch.setattr(launcher, "_has_console", lambda: False)  # as from a desktop shortcut, or a service
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url) or True)
    inst = app.start("--window", mode)
    port, token = inst["port"], inst["token"]
    first = fetch_info(port, token)["pid"]
    post(port, token, "/crash")
    wait_for(lambda: (fetch_info(port, token) or {}).get("pid") not in (None, first))
    post(port, token, "/crash")
    assert app.finish() == 1
    assert "The CAD engine keeps stopping" in capsys.readouterr().err
    assert not os.path.exists(app.folder.instance)
    reasons = [url for url in opened if url.endswith("problem.html")]
    if mode == "none":
        assert opened == [] and not os.path.exists(app.folder.problem)
    else:
        assert len(opened) == 2 and len(reasons) == 1  # the app's own page, then why it closed
        assert "<h1>The CAD engine keeps stopping</h1>" in open(app.folder.problem).read()


def control_post(info, action, timeout=30):
    req = urllib.request.Request("%s/%s" % (info["control"]["url"], action), method="POST",
                                 data=info["control"]["key"].encode())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return r.status


@posix_only
def test_stop_ends_a_hung_engine_and_quit_does_too(app, capsys, monkeypatch):
    """The page's Stop does not end when FreeCAD hangs: the page then asks the app, which ends the
    engine and starts a fresh one. Quit ends a hung engine too, and answers once it is gone."""
    monkeypatch.setattr(engine_module, "TERMINATE_GRACE", 0.5)
    monkeypatch.setattr(launcher, "ANSWER_TIMEOUT", 1.0)
    monkeypatch.setattr(launcher, "MAX_RESTARTS", 0)  # an ended engine is not a crash
    record = traced(monkeypatch)
    app.engines = [fake_engine(FAKE_ENGINE_STUBBORN=1)]
    inst = app.start("--window", "none")
    port, token = inst["port"], inst["token"]
    info = fetch_info(port, token)
    assert info["control"]["url"].startswith("http://127.0.0.1:") and len(info["control"]["key"]) >= 32

    first = info["pid"]
    assert post(port, token, "/hang") == 200
    wait_for(lambda: fetch_info(port, token, timeout=1) is None)
    with within(5, "Ending a hung engine for Stop", first, record, app.folder.log):
        assert control_post(info, "restart") == 200
    assert gone(first)
    second = wait_for(lambda: (fetch_info(port, token) or {}).get("pid") not in (None, first)
                      and fetch_info(port, token)["pid"])
    assert "did not stop when asked and was ended; starting it again" in capsys.readouterr().out

    assert post(port, token, "/hang?child=1") == 200
    child = int(wait_for(lambda: os.path.exists(os.path.join(app.data, "child.pid"))
                         and open(os.path.join(app.data, "child.pid")).read()))
    with within(6, "Quitting with a hung engine", second, record, app.folder.log):
        assert control_post(info, "quit") == 200  # answered once the engine is gone
    assert gone(second) and wait_for(lambda: gone(child), timeout=5)
    assert app.finish() == 0
    assert not os.path.exists(app.folder.instance)


def test_a_stale_instance_file_is_not_a_running_app(app):
    app.folder.write(app.folder.instance, json.dumps({"pid": 1, "port": free_port(), "token": "old"}))
    assert launcher._running_instance(app.folder) is None
    for bad in ("{}", "[]", "{\"port\": \"x\", \"token\": \"t\"}", "nonsense"):
        app.folder.write(app.folder.instance, bad)
        assert launcher._running_instance(app.folder) is None


def test_check_reports_what_works(app, capsys):
    broken = fake_engine(FAKE_ENGINE_FAIL="segfault in libcoin")
    app.engines = [broken, fake_engine()]
    assert launcher.main(app.argv("--check")) == 0
    out = capsys.readouterr().out
    assert "does not work: fake FreeCAD (test)" in out and "segfault in libcoin" in out
    assert "works: FreeCAD 9.9 (fake FreeCAD), found test" in out
    assert not os.path.exists(app.folder.instance)  # a check leaves nothing running or remembered
    assert not os.path.exists(launcher.engine_memory())

    app.engines = [broken]
    assert launcher.main(app.argv("--check")) == 2
    assert launcher.main(app.argv("--window", "none")) == 2
    err = capsys.readouterr().err
    assert "The CAD engine did not start" in err and "segfault in libcoin" in err and "engine.log" in err


def test_without_freecad_the_app_says_how_to_get_it(app, capsys):
    app.engines = []
    assert launcher.main(app.argv("--window", "none")) == 2
    err = capsys.readouterr().err
    assert "FreeCAD was not found" in err and freecad.DOWNLOAD_URL in err
    assert launcher.main(app.argv("--window", "none", "--freecad", "/no/such/place")) == 2
    assert "No FreeCAD was found at /no/such/place" in capsys.readouterr().err


def test_a_problem_without_a_console_opens_as_a_page(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(launcher, "_has_console", lambda: False)
    folder = launcher.AppFolder(str(tmp_path))
    launcher.problem(folder, "FreeCAD was not found", "Install <FreeCAD> & try again", True)
    assert opened and opened[0].startswith("file://") and opened[0].endswith("problem.html")
    page = open(folder.problem).read()
    assert "<h1>FreeCAD was not found</h1>" in page and "Install &lt;FreeCAD&gt; &amp; try again" in page
    launcher.problem(folder, "x", "y", False)  # e.g. --window none: stderr only
    monkeypatch.setattr(launcher, "_has_console", lambda: True)
    launcher.problem(folder, "x", "y", True)
    assert len(opened) == 1


@posix_only
def test_app_with_a_freecad_found_by_path(tmp_path, capsys):
    """The whole way: --freecad names an installation folder; its freecadcmd is started with the boot script."""
    install = tmp_path / "FreeCAD"
    cmd = program(install / "bin" / "freecadcmd",
                  "#!/bin/sh\nexec '%s' '%s' \"$@\"\n" % (sys.executable, FAKE_ENGINE))
    data = str(tmp_path / "projects")
    argv = ["--config", str(tmp_path / "config.json"), "--data", data, "--freecad", str(install)]
    assert cli.main(argv + ["--check"]) == 0  # no command: the desktop app
    out = capsys.readouterr().out
    assert "works: FreeCAD 9.9 (%s), found --freecad" % cmd in out


# ----------------------------------------------------------------------
# the window
# ----------------------------------------------------------------------

FAKE_BROWSER = """#!%s
import json, os, sys, time
with open(os.environ["FAKE_BROWSER_OUT"], "w") as fh:
    json.dump(sys.argv[1:], fh)
time.sleep(float(os.environ.get("FAKE_BROWSER_SECONDS", "60")))
""" % sys.executable


@pytest.fixture
def browser(tmp_path, monkeypatch):
    out = tmp_path / "browser-args.json"
    monkeypatch.setenv("FAKE_BROWSER_OUT", str(out))
    path = program(tmp_path / "bin" / "chromium", FAKE_BROWSER)
    return types.SimpleNamespace(path=path, args=lambda: wait_for(lambda: out.exists() and out.read_text())
                                 and json.loads(out.read_text()))


def test_find_browser(tmp_path):
    assert window.find_browser({"PATH": str(tmp_path)}, "linux") in (None, window.find_browser({"PATH": ""}, "linux"))
    if os.name != "nt":
        edge = program(tmp_path / "microsoft-edge")
        assert window.find_browser({"PATH": str(tmp_path)}, "linux") == edge
        mine = program(tmp_path / "elsewhere" / "my-browser")
        assert window.find_browser({"PATH": str(tmp_path), window.BROWSER_ENV: mine}, "linux") == mine
        assert window.find_browser({"PATH": str(tmp_path), window.BROWSER_ENV: "microsoft-edge"}, "linux") == edge
    assert window.find_browser({"PATH": str(tmp_path), window.BROWSER_ENV: "no-such-browser"}, "linux") is None
    chrome = tmp_path / "pf" / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_text("")
    assert window.find_browser({"PATH": "", "ProgramFiles": str(tmp_path / "pf")}, "win32") == str(chrome)


@posix_only
def test_app_window_is_a_browser_with_its_own_profile(tmp_path, browser):
    page = str(tmp_path / "open.html")
    environ = {"PATH": "", window.BROWSER_ENV: browser.path, window.BROWSER_ARGS_ENV: "--ozone-platform=x11 '--a b'"}
    win = window.open_window("app", page, "http://127.0.0.1:1/login?token=SECRET", str(tmp_path / "profile"), environ)
    try:
        assert win.kind == "app" and win.tracks_close and "chromium" in win.description
        args = browser.args()
        assert args[0] == "--app=" + window._file_url(page) and args[1] == "--user-data-dir=" + str(tmp_path / "profile")
        assert args[-2:] == ["--ozone-platform=x11", "--a b"] and "--no-first-run" in args
        assert "SECRET" not in " ".join(args)  # other users can read a process's command line
        assert os.path.isdir(str(tmp_path / "profile"))

        # the engine is gone (Quit in the app): the window is closed
        calls = []
        win.run(lambda: calls.append(1) is None and len(calls) < 3, interval=0.01)
        assert len(calls) == 3 and win.proc.poll() is not None
    finally:
        win.close()


@posix_only
def test_closing_the_app_window_ends_the_app(tmp_path, browser, monkeypatch):
    monkeypatch.setenv("FAKE_BROWSER_SECONDS", "0.3")
    monkeypatch.setattr(window.BrowserAppWindow, "HANDOFF_SECONDS", 0.0)
    win = window.BrowserAppWindow(browser.path, "file:///x", str(tmp_path / "profile"))
    started = time.monotonic()
    win.run(lambda: True, interval=0.01)  # returns although the engine is alive: the window was closed
    assert time.monotonic() - started < 10 and win.proc.poll() == 0


@posix_only
def test_a_browser_that_hands_the_window_on_is_not_taken_for_a_closed_window(tmp_path, browser, monkeypatch):
    monkeypatch.setenv("FAKE_BROWSER_SECONDS", "0")  # e.g. a second window of a profile that is already running
    win = window.BrowserAppWindow(browser.path, "file:///x", str(tmp_path / "profile"))
    calls = []
    win.run(lambda: calls.append(1) is None and len(calls) < 5, interval=0.01)
    assert len(calls) == 5  # kept running until the engine stopped (the page tells the engine when it closes)


def test_native_window(monkeypatch):
    events, shown = [], threading.Event()

    class FakeWindow:
        def destroy(self):
            events.append("destroy")
            shown.set()

    fake = types.ModuleType("webview")
    fake.settings = {}
    fake.create_window = lambda title, url, **kw: events.append((title, url, kw)) or FakeWindow()
    fake.start = lambda: shown.wait(10)  # blocks while the window is open
    monkeypatch.setitem(sys.modules, "webview", fake)

    win = window.open_window("auto", "/x/open.html", "http://127.0.0.1:1/login?token=t", "/x/profile", {"PATH": ""})
    assert win.kind == "native" and win.tracks_close
    assert events == [("CAD Copilot", "http://127.0.0.1:1/login?token=t",
                       {"width": 1440, "height": 900, "min_size": (800, 500)})]
    assert fake.settings == {"ALLOW_DOWNLOADS": True}
    alive = iter([True, True, False])
    win.run(lambda: next(alive, False), interval=0.01)  # the engine stops: the window is closed
    assert events[-1] == "destroy"


def test_window_fallbacks(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)  # pywebview is not installed
    monkeypatch.setattr(window, "find_browser", lambda environ=None, platform=None: None)
    opened = []
    monkeypatch.setattr(window.webbrowser, "open", lambda url: opened.append(url) or True)
    page = str(tmp_path / "open.html")
    login = "http://127.0.0.1:1/login?token=SECRET"

    win = window.open_window("auto", page, login, str(tmp_path / "profile"), {})
    assert win.kind == "browser" and not win.tracks_close and opened == [window._file_url(page)]
    assert window.open_window("none", page, login, "", {}).kind == "none" and len(opened) == 1

    with pytest.raises(window.WindowError, match="pywebview is not installed"):
        window.open_window("native", page, login, "", {})
    with pytest.raises(window.WindowError, match="no Chrome, Edge"):
        window.open_window("app", page, login, "", {})
    monkeypatch.setattr(window.webbrowser, "open", lambda url: False)
    with pytest.raises(window.WindowError) as err:
        window.open_window("auto", page, login, "", {})
    assert all(kind in str(err.value) for kind in ("native:", "app:", "browser: no web browser"))

    # without a window to watch, run() lasts as long as the engine
    alive = iter([True, True])
    window.NoWindow().run(lambda: next(alive, False), interval=0.01)


@posix_only
def test_second_start_opens_a_browser_window_not_a_web_view(app, browser, monkeypatch):
    """The second process leaves at once, so the window cannot be a web view inside it."""
    fake = types.ModuleType("webview")
    fake.create_window = lambda *a, **kw: pytest.fail("a web view would close with the second process")
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setenv(window.BROWSER_ENV, browser.path)
    monkeypatch.setenv("FAKE_BROWSER_SECONDS", "0")
    inst = app.start("--window", "none")
    assert launcher.main(app.argv()) == 0  # --window auto
    assert browser.args()[0] == "--app=" + window._file_url(app.folder.page)
    post(inst["port"], inst["token"], "/api/quit")
    assert app.finish() == 0


# ----------------------------------------------------------------------
# the command line
# ----------------------------------------------------------------------

@pytest.mark.parametrize("argv, expected", [
    ([], ["app"]),
    (["--freecad", "/x"], ["app", "--freecad", "/x"]),
    (["--config", "c.json"], ["--config", "c.json", "app"]),
    (["--config=c.json", "--window", "none"], ["--config=c.json", "app", "--window", "none"]),
    (["--config", "c.json", "chat", "--prompt", "x"], ["--config", "c.json", "chat", "--prompt", "x"]),
    (["serve", "--open"], ["serve", "--open"]),
    (["app", "--check"], ["app", "--check"]),
    (["--help"], ["--help"]),
    (["--version"], ["--version"]),
    (["profiles"], ["profiles"]),
])
def test_without_a_command_the_command_line_starts_the_app(argv, expected):
    assert cli._default_to_app(list(argv)) == expected


def test_app_command(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(launcher, "run", lambda args: seen.append(args) or 0)
    assert cli.main(["--config", "c.json", "--freecad", "/x", "--window", "browser", "--data", str(tmp_path)]) == 0
    assert cli.main(["app", "--check", "--port", "8123"]) == 0
    first, second = seen
    assert (first.config, first.freecad, first.window, first.data, first.check) == ("c.json", "/x", "browser",
                                                                                    str(tmp_path), False)
    assert (second.check, second.port, second.window, second.freecad, second.max_upload_mb) == (True, 8123, "auto",
                                                                                                None, 512)
    # the engine itself is `serve --managed`
    args = cli.build_parser().parse_args(["serve", "--managed", "--port", "1"])
    assert args.managed is True and cli.build_parser().parse_args(["serve"]).managed is False
