"""What differs between Linux, macOS and Windows, and between browsers: command lines with Windows
paths, MCP client setups, signing in browsers that cannot read the app's private page (snap and
Flatpak browsers), and the page's own browser support (Safari 14.1+)."""

import json
import ntpath
import os
import random
import re
import time
import types
import urllib.error
import urllib.parse
import urllib.request

import pytest

from cad_copilot import cli
from cad_copilot.cli import join_command_line, split_command_line
from cad_copilot.desktop import launcher, window
from cad_copilot.mcp import connect
from cad_copilot.web import server
from cad_copilot.web.server import TICKET_SECONDS, WebApp, login_ticket, make_server

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cad_copilot", "web", "static")


# ----------------------------------------------------------------------
# command lines
# ----------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    (r"mcp --root C:\Users\me\cad", ["mcp", "--root", r"C:\Users\me\cad"]),
    (r'mcp --root "C:\Users\Jane Doe\My CAD" --open "C:\Users\Jane Doe\a b.FCStd"',
     ["mcp", "--root", r"C:\Users\Jane Doe\My CAD", "--open", r"C:\Users\Jane Doe\a b.FCStd"]),
    (r"--root \\server\share\cad", ["--root", r"\\server\share\cad"]),  # a UNC path
    (r'--root "C:\cad\\" next', ["--root", "C:\\cad\\", "next"]),  # a trailing backslash, written twice
    (r'chat --prompt "a \"quoted\" word" --save C:\x.FCStd', ["chat", "--prompt", 'a "quoted" word', "--save", r"C:\x.FCStd"]),
    ("--prompt it's  ''  fine", ["--prompt", "it's", "''", "fine"]),  # single quotes are plain characters
    ('a "" b\tc', ["a", "", "b", "c"]),
    ("  ", []),
])
def test_windows_command_lines_keep_backslashes(text, expected):
    assert split_command_line(text, windows=True) == expected


def test_posix_command_lines_are_shell_quoted():
    assert split_command_line("mcp --root '/home/me/My CAD' --open a\\ b.FCStd", windows=False) == [
        "mcp", "--root", "/home/me/My CAD", "--open", "a b.FCStd"]


def test_joined_command_lines_split_back_into_the_same_arguments():
    rnd = random.Random(7)
    for _ in range(3000):
        args = ["".join(rnd.choice("ab \t\\\"':x") for _ in range(rnd.randint(0, 7))) for _ in range(rnd.randint(0, 4))]
        for windows in (True, False):
            assert split_command_line(join_command_line(args, windows), windows) == args
    args = ["mcp", "--root", r"C:\Program Files\FreeCAD 1.0\my cad", "--open", "C:\\a\\"]
    assert join_command_line(args, windows=True) == r'mcp --root "C:\Program Files\FreeCAD 1.0\my cad" --open C:\a\ '.strip()
    assert split_command_line(join_command_line(args, windows=True), windows=True) == args


def test_cad_copilot_args_with_a_windows_path(monkeypatch):
    """The documented Windows setup: freecadcmd with the options in $CAD_COPILOT_ARGS."""
    seen = []
    monkeypatch.setattr(cli, "cmd_config_path", lambda args: seen.append(args.config) or 0)
    path = r"C:\Users\Jane Doe\AppData\Roaming\cad-copilot\config.json"
    monkeypatch.setenv("CAD_COPILOT_ARGS", '--config "%s" config-path' % path)
    monkeypatch.setattr(cli.os, "name", "nt")
    try:
        assert cli.main() == 0
    finally:
        monkeypatch.undo()
    assert seen == [path]


# ----------------------------------------------------------------------
# MCP client setups
# ----------------------------------------------------------------------

def test_mcp_client_setup_with_windows_paths(monkeypatch):
    """The setup FreeCAD's MCP dialog shows is valid JSON with Windows paths (backslashes, spaces)."""
    conn = r"C:\Users\Jane Doe\AppData\Roaming\FreeCAD\v1-1\cad_copilot\mcp.json"
    package = r"C:\Users\Jane Doe\AppData\Roaming\FreeCAD\Mod\cad copilot\cad_copilot"
    with monkeypatch.context() as m:
        m.setattr(connect, "PACKAGE_DIR", package)
        m.setattr(connect.os, "path", ntpath)
        m.setattr(connect.os, "name", "nt")
        text = connect.client_setup("http://127.0.0.1:8766/mcp", "tok", conn)
    assert "\\\\Jane Doe\\\\" in text  # escaped as JSON requires
    server_setup = json.loads(text[text.index("{"):])["mcpServers"]["freecad"]
    assert server_setup["command"] == "python"
    assert server_setup["args"] == ["-m", "cad_copilot", "mcp", "--connect", conn]
    assert server_setup["env"]["PYTHONPATH"] == r"C:\Users\Jane Doe\AppData\Roaming\FreeCAD\Mod\cad copilot"


def test_readme_mcp_setups_are_valid_json():
    """The README's client configurations parse, and their $CAD_COPILOT_ARGS split as intended."""
    readme = open(os.path.join(os.path.dirname(STATIC), "..", "..", "README.md"), encoding="utf-8").read()
    blocks = re.findall(r"```json\n(.*?)```", readme, re.S)
    found = {}
    for block in blocks:
        for setup in json.loads(block).get("mcpServers", {}).values():
            args = setup.get("env", {}).get("CAD_COPILOT_ARGS")
            if args:
                found[setup["command"]] = split_command_line(args, windows=setup["command"].endswith(".exe"))
    assert found[r"C:\Program Files\FreeCAD 1.0\bin\freecadcmd.exe"] == ["mcp", "--root", r"C:\Users\me\My CAD"]
    assert found["/usr/bin/freecadcmd"] == ["mcp", "--root", "/home/me/cad"]


# ----------------------------------------------------------------------
# one-time sign-in addresses (browsers that cannot read the private page)
# ----------------------------------------------------------------------

def test_login_tickets_work_once_and_not_for_long():
    app = WebApp(None, token="tok")
    ticket = login_ticket("tok")
    assert app.redeem_ticket(ticket) and not app.redeem_ticket(ticket)  # once
    assert not WebApp(None, token="other").redeem_ticket(login_ticket("tok"))  # another session's
    assert not WebApp(None).redeem_ticket(login_ticket("tok"))  # no session token: no tickets
    now = time.time()
    assert not app.redeem_ticket(login_ticket("tok", now=now - TICKET_SECONDS - 5))  # expired
    assert app.redeem_ticket(login_ticket("tok", now=now - TICKET_SECONDS + 30))
    assert not app.redeem_ticket(login_ticket("tok", now=now + 3600))  # made to last too long
    expires, nonce, mac = login_ticket("tok").split(".")
    for bad in ("", "x", "a.b.c", "%s.%s.%s" % (int(expires) + 60, nonce, mac), "%s.%s.%s0" % (expires, nonce, mac),
                "-1.%s.%s" % (nonce, mac), "tok"):
        assert not app.redeem_ticket(bad), bad
    assert "tok" not in login_ticket("tok")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def test_login_with_a_ticket_sets_the_session_cookie():
    httpd = make_server(None, "127.0.0.1", 0, token="tok-123")
    import threading

    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

    def get(url, headers=None):
        req = urllib.request.Request(url, headers=headers or {})
        try:
            with opener.open(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    try:
        url = launcher.ticket_url(port, "tok-123")
        assert url.startswith("http://127.0.0.1:%d/login?ticket=" % port) and "tok-123" not in url
        status, headers, raw = get(url)
        cookie = "cad_copilot_%d=tok-123" % port
        assert status == 200 and headers["Set-Cookie"].startswith(cookie + ";") and b'url=/"' in raw
        status, _, raw = get(url)  # used up
        assert status == 403 and b"expired" in raw
        # ... but a browser that is signed in already (the sign-in page reloaded) just goes on to the app
        status, headers, _ = get(url, {"Cookie": cookie})
        assert status == 303 and headers["Location"] == "/"
        assert get("http://127.0.0.1:%d/login?ticket=%s" % (port, urllib.parse.quote(login_ticket("other"))))[0] == 403
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def opened(monkeypatch):
    """What the window would show: BrowserTab and BrowserAppWindow record instead of starting browsers."""
    seen = []
    monkeypatch.setattr(window.webbrowser, "open", lambda url: seen.append(("tab", url)) or True)
    monkeypatch.setattr(window, "BrowserAppWindow", lambda browser, url, profile, extra=():
                        seen.append(("app", url, profile)) or types.SimpleNamespace(kind="app"))
    monkeypatch.setitem(__import__("sys").modules, "webview", None)  # no pywebview
    return seen


def test_linux_default_browser_gets_a_sign_in_address_not_a_hidden_file(tmp_path, opened, monkeypatch):
    """Ubuntu's default Firefox is a snap, which cannot read ~/.local/share/.../.app/open.html."""
    monkeypatch.setattr(window, "find_browser", lambda environ=None, platform=None: None)
    page, profile = str(tmp_path / ".app" / "open.html"), str(tmp_path / ".app" / "window")
    tickets = iter(["http://127.0.0.1:1/login?ticket=one", "http://127.0.0.1:1/login?ticket=two"])
    login = "http://127.0.0.1:1/login?token=SECRET"
    for platform in ("linux", "darwin", "win32"):
        window.open_window("auto", page, login, profile, {}, ticket_url=lambda: next(tickets), platform=platform)
    assert opened == [("tab", "http://127.0.0.1:1/login?ticket=one"),
                      ("tab", window._file_url(page)), ("tab", window._file_url(page))]
    assert all("SECRET" not in str(o) for o in opened)


def test_snap_browsers(tmp_path, opened):
    wrapper = tmp_path / "chromium-browser"  # Ubuntu's transitional /usr/bin/chromium-browser
    wrapper.write_text("#!/bin/sh\n# start the snap\nexec /snap/bin/chromium \"$@\"\n")
    plain = tmp_path / "google-chrome"
    plain.write_text("#!/bin/sh\nexec /opt/google/chrome/chrome \"$@\"\n")
    assert window.snap_name(str(wrapper)) == "chromium"
    assert window.snap_name(str(plain)) is None and window.snap_name(str(tmp_path / "missing")) is None
    if os.name != "nt":
        assert window.snap_name("/snap/bin/firefox") == "firefox"

    page, profile = str(tmp_path / ".app" / "open.html"), str(tmp_path / ".app" / "window")
    environ = {"PATH": "", "HOME": str(tmp_path / "home"), window.BROWSER_ENV: str(wrapper)}
    ticket = lambda: "http://127.0.0.1:1/login?ticket=t"  # noqa: E731
    window.open_window("app", page, "login", profile, environ, ticket_url=ticket, platform="linux")
    kind, url, snap_profile = opened[-1]
    # the snap cannot read the hidden folder: an address, and a profile in the snap's own folder
    assert url == ticket() and snap_profile.startswith(os.path.join(str(tmp_path / "home"), "snap", "chromium", "common", ""))
    environ[window.BROWSER_ENV] = str(plain)
    window.open_window("app", page, "login", profile, environ, ticket_url=ticket, platform="linux")
    assert opened[-1] == ("app", window._file_url(page), profile)  # other browsers keep the private page


# ----------------------------------------------------------------------
# the page in older browsers (target: Safari 14.1, Chrome/Edge/Firefox 90)
# ----------------------------------------------------------------------

def _static(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as fh:
        return fh.read()


def test_compat_script_runs_first_and_is_plain_es5():
    html = _static("index.html")
    scripts = re.findall(r'<script src="/static/([\w.]+)"( defer)?></script>', html)
    assert scripts[0] == ("compat.js", " defer") and all(defer for _, defer in scripts)  # in order, after parsing
    assert "type=\"module\"" not in html and "importmap" not in html
    code = re.sub(r"/\*.*?\*/|//[^\n]*", "", _static("compat.js"), flags=re.S)
    for pattern in (r"=>", r"\bconst\b", r"\blet\b", r"`", r"\bclass\b", r"\.\.\.", r"\?\.", r"\?\?"):
        assert not re.search(pattern, code), pattern


# APIs and syntax that Safari 14.1 lacks (the page's scripts are classic scripts, not modules)
_TOO_NEW_JS = {
    r"\bstructuredClone\b": "structuredClone (Safari 15.4)",
    r"\.at\(": "Array/String.prototype.at (Safari 15.4)",
    r"\bObject\.hasOwn\b": "Object.hasOwn (Safari 15.4)",
    r"\.findLast(Index)?\(": "findLast (Safari 15.4)",
    r"\.(toSorted|toReversed|toSpliced)\(": "change-array-by-copy (Safari 16)",
    r"\bObject\.groupBy\b|\bMap\.groupBy\b": "groupBy (Safari 17.4)",
    r"\bcrypto\.randomUUID\b": "crypto.randomUUID (Safari 15.4)",
    r"\bAbortSignal\.(timeout|any)\b": "AbortSignal.timeout (Safari 16)",
    r"\brequestIdleCallback\b": "requestIdleCallback (no Safari)",
    r"\.requestSubmit\(": "requestSubmit (Safari 16)",
    r"\.showPicker\(": "showPicker (Safari 16)",
    r"\.checkVisibility\(": "checkVisibility (Safari 17.4)",
    r"\bstatic\s*\{": "class static blocks (Safari 16.4)",
    r"(?<![\w$])#[A-Za-z_]\w*\s*(=|;|\()|this\.#": "private class members (Safari 15)",
    r"^\s*import\s|^\s*export\s": "ES modules",
    r":has\(": ":has() (Safari 15.4)",
    r"\bnew\s+Worker\(.*type": "module workers",
}

_TOO_NEW_CSS = {
    r"aspect-ratio": "aspect-ratio (Safari 15)",
    r"@container": "container queries (Safari 16)",
    r"@layer": "cascade layers (Safari 15.4)",
    r"\b\d+(\.\d+)?(dvh|svh|lvh|dvw)\b": "dynamic viewport units (Safari 15.4)",
    r"text-wrap": "text-wrap (Safari 17.4)",
}


def test_page_scripts_avoid_what_safari_14_lacks():
    for name in sorted(os.listdir(STATIC)):
        if not name.endswith(".js"):
            continue
        code = _static(name)
        # leave out shader sources and comments, which are not JavaScript
        code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
        code = "\n".join(line.split("// ")[0] for line in code.splitlines())
        for pattern, what in _TOO_NEW_JS.items():
            hits = [line for line in code.splitlines() if re.search(pattern, line)]
            hits = [h for h in hits if not h.lstrip().startswith("#") and "#extension" not in h and "#version" not in h]
            assert not hits, "%s uses %s: %s" % (name, what, hits[:3])


def test_page_styles_avoid_what_safari_14_lacks():
    css = re.sub(r"/\*.*?\*/", "", _static("app.css"), flags=re.S)
    for pattern, what in _TOO_NEW_CSS.items():
        assert not re.search(pattern, css), what
    # newer colour functions only behind @supports: with var() inside, an unknown one is not skipped
    # like other unknown values (it is "invalid at computed-value time"), so there is no fallback
    outside = re.sub(r"@supports[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    for func in ("color-mix(", "oklch(", "oklab(", "lab(", "lch(", "color("):
        assert func not in outside.replace("-color(", ""), func
    # A rule with a selector Safari 14 does not know is dropped, which is fine for an extra (:has() on
    # narrow screens, :focus-visible), but in a selector list it takes the others with it.
    for rule in re.findall(r"([^{}]+)\{", css):
        if ":focus-visible" in rule or ":has(" in rule:
            assert "," not in rule, rule.strip()


def test_page_has_a_visible_failure_instead_of_a_blank_page():
    assert "<noscript>" in _static("index.html")
    assert "window.CopilotReady = true" in _static("app.js")
    compat = _static("compat.js")
    assert "window.CopilotReady" in compat and "boot-failure" in compat and ".boot-failure" in _static("app.css")
    assert server._CONTENT_TYPES[".js"].startswith("text/javascript")  # not text/plain from a system's mimetypes
