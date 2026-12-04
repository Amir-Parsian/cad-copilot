"""The app's window.

Three ways to show the interface, tried in this order (``--window auto``):

* ``native``: a real application window through `pywebview <https://pywebview.flowrl.com>`_, if it is
  installed (``pip install pywebview``);
* ``app``: a Chromium-family browser (Chrome, Edge, Chromium, Brave, Vivaldi) in app mode: a window
  without tabs or address bar, with a browser profile of its own, so it is separate from the user's
  browsing and closing the window ends the app;
* ``browser``: a tab in the default browser.

Every window has ``run(alive)``: it blocks until the window is closed, or until ``alive()``
returns False (the engine is gone), and then closes the window.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from typing import Callable, List, Mapping, Optional, Sequence

BROWSER_ENV = "CAD_COPILOT_BROWSER"
BROWSER_ARGS_ENV = "CAD_COPILOT_BROWSER_ARGS"
MODES = ("auto", "native", "app", "browser", "none")
SIZE = (1440, 900)

_BROWSER_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge",
                  "microsoft-edge-stable", "brave-browser", "vivaldi", "chrome", "msedge")
_MAC_BROWSERS = ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser", "Vivaldi")
_WIN_BROWSERS = (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe"),
                 ("Chromium", "Application", "chrome.exe"),
                 ("BraveSoftware", "Brave-Browser", "Application", "brave.exe"))


class WindowError(Exception):
    """The requested kind of window is not available."""


class Window:
    kind = ""
    description = ""
    #: True when run() returns by itself once the user closes the window
    tracks_close = False

    def run(self, alive: Callable[[], bool], interval: float = 0.3) -> None:
        """Without a window to watch: wait until the engine is gone (Quit in the page, or Ctrl+C here)."""
        while alive():
            time.sleep(interval)

    def close(self) -> None:
        pass


def find_browser(environ: Optional[Mapping[str, str]] = None, platform: Optional[str] = None) -> Optional[str]:
    """A Chromium-family browser that can open an app-mode window."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    named = environ.get(BROWSER_ENV)
    if named:
        return named if os.path.isfile(named) else shutil.which(named, path=environ.get("PATH"))
    if platform == "darwin":
        for base in ("/Applications", os.path.expanduser("~/Applications")):
            for name in _MAC_BROWSERS:
                path = os.path.join(base, name + ".app", "Contents", "MacOS", name)
                if os.path.isfile(path):
                    return path
    elif platform.startswith("win"):
        for base in (environ.get("ProgramFiles"), environ.get("ProgramFiles(x86)"), environ.get("LOCALAPPDATA")):
            for parts in _WIN_BROWSERS:
                path = os.path.join(base or "", *parts)
                if base and os.path.isfile(path):
                    return path
    for name in _BROWSER_NAMES:
        path = shutil.which(name, path=environ.get("PATH"))
        if path:
            return path
    if platform not in ("darwin",) and not platform.startswith("win"):
        for path in sorted(glob.glob("/opt/google/chrome*/chrome")):
            return path
    return None


class BrowserAppWindow(Window):
    """A Chromium-family browser in app mode, with a profile of its own."""

    kind = "app"
    tracks_close = True
    # A browser that hands the window to another process ends within moments of starting.
    HANDOFF_SECONDS = 4.0

    def __init__(self, browser: str, url: str, profile_dir: str, extra_args: Sequence[str] = ()) -> None:
        self.description = "its own window (%s)" % os.path.basename(browser)
        os.makedirs(profile_dir, exist_ok=True)
        cmd: List[str] = [browser, "--app=" + url, "--user-data-dir=" + profile_dir, "--no-first-run",
                          "--no-default-browser-check", "--disable-background-mode", "--class=cad-copilot",
                          "--window-size=%d,%d" % SIZE] + list(extra_args)
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise WindowError("could not start %s: %s" % (browser, exc))
        self.started = time.monotonic()

    def run(self, alive: Callable[[], bool], interval: float = 0.3) -> None:
        while self.proc.poll() is None:
            if not alive():
                self.close()
                return
            time.sleep(interval)
        if time.monotonic() - self.started < self.HANDOFF_SECONDS:
            # The browser passed the window on (to a running instance of this profile, or a process of
            # its own) and left: it cannot be watched. The page tells the engine when it is closed.
            Window.run(self, alive, interval)

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass


class NativeWindow(Window):
    """A window of the operating system's web view, through pywebview."""

    kind = "native"
    tracks_close = True
    description = "its own window (pywebview)"

    def __init__(self, url: str, title: str = "CAD Copilot") -> None:
        try:
            import webview  # type: ignore
        except ImportError:
            raise WindowError("pywebview is not installed (pip install pywebview)")
        self.webview = webview
        try:
            webview.settings["ALLOW_DOWNLOADS"] = True  # the model and file downloads
        except (AttributeError, TypeError, KeyError):
            pass
        self.window = webview.create_window(title, url, width=SIZE[0], height=SIZE[1], min_size=(800, 500))

    def run(self, alive: Callable[[], bool], interval: float = 0.3) -> None:
        closed = threading.Event()

        def watch() -> None:
            while not closed.wait(interval):
                if not alive():
                    self.close()
                    return

        threading.Thread(target=watch, name="cad-copilot-watch", daemon=True).start()
        try:
            self.webview.start()  # returns when the window is closed; must run on the main thread
        finally:
            closed.set()

    def close(self) -> None:
        try:
            self.window.destroy()
        except Exception:
            pass


class BrowserTab(Window):
    kind = "browser"
    description = "a tab in your web browser"

    def __init__(self, url: str) -> None:
        if not webbrowser.open(url):
            raise WindowError("no web browser could be opened")


class NoWindow(Window):
    kind = "none"
    description = "no window"


def open_window(mode: str, page_file: str, login_url: str, profile_dir: str,
                environ: Optional[Mapping[str, str]] = None) -> Window:
    """Open the app's window. ``page_file`` is a private local page that signs the browser in and
    moves on to the app; ``login_url`` does the same but shows the session token, so it is only
    handed to a web view inside this process."""
    environ = os.environ if environ is None else environ
    if mode == "none":
        return NoWindow()
    file_url = _file_url(page_file)
    errors: List[str] = []
    for kind in (("native", "app", "browser") if mode == "auto" else (mode,)):
        try:
            if kind == "native":
                return NativeWindow(login_url)
            if kind == "app":
                browser = find_browser(environ)
                if browser is None:
                    raise WindowError("no Chrome, Edge, Chromium, Brave or Vivaldi was found (set %s)" % BROWSER_ENV)
                import shlex

                return BrowserAppWindow(browser, file_url, profile_dir, shlex.split(environ.get(BROWSER_ARGS_ENV, "")))
            if kind == "browser":
                return BrowserTab(file_url)
        except WindowError as exc:
            errors.append("%s: %s" % (kind, exc))
    raise WindowError("; ".join(errors) or "unknown window mode %r" % mode)


def _file_url(path: str) -> str:
    from pathlib import Path

    return Path(os.path.abspath(path)).as_uri()
