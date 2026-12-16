"""The page's Settings dialog over HTTP, the session token and what the desktop app's engine adds
(quit, open pages). Fake CAD backend, no FreeCAD needed."""

import json
import os
import sys
import threading
import time
import types
import urllib.request
from types import SimpleNamespace

import pytest

from openfillet import config as config_module
from openfillet.config import Profile, Settings, load_settings, save_settings
from openfillet.llm import ChatResponse, Message
from openfillet.llm.types import STOP_END, TextBlock
from openfillet.web.server import make_server
from openfillet.web.service import DESKTOP_PROMPT, ENVIRONMENT_PROMPT, FreeCADWorker, ProjectService
from openfillet.web.settings import apply_update, profile_from_json, public_settings
from openfillet.web.store import ProjectStore, StoreError

from test_web import Client, FakeBackend, Scripted, make_registry, new_project

SECRET = "sk-secret-0123456789"


class Probe:
    """Stands in for a provider in "Fetch models" and "Test connection"; records the profiles it got."""

    def __init__(self):
        self.profiles = []
        self.fail = None

    def __call__(self, profile):
        self.profiles.append(profile)
        return self

    def list_models(self):
        if self.fail:
            raise RuntimeError(self.fail)
        return ["model-a", "model-b"]

    def generate(self, request, on_event=None, cancel=None):
        if self.fail:
            raise RuntimeError(self.fail)
        return ChatResponse(Message("assistant", [TextBlock("OK")]), STOP_END, model="model-a")


def start(tmp_path, monkeypatch, token=None, quit_calls=None, writable=True, desktop=False):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    path = str(tmp_path / "config.json")
    settings = Settings(profiles=[Profile.from_preset("ollama"), Profile.from_preset("anthropic")])
    settings.active_profile = settings.profiles[0].id
    settings.profiles[1].api_key = SECRET
    settings.mcp_port = 9999  # a setting the page does not edit
    save_settings(settings, path)
    worker = FreeCADWorker()
    worker.start()
    probe = Probe()
    provider = Scripted()
    service = ProjectService(
        ProjectStore(str(tmp_path / "projects")), FakeBackend(), worker, settings_loader=lambda: load_settings(path),
        provider_factory=lambda profile: provider, registry_factory=make_registry,
        settings_saver=(lambda new: save_settings(new, path)) if writable else None, settings_path=path,
        probe_factory=probe, desktop=desktop)
    on_quit = None if quit_calls is None else (lambda: quit_calls.append(1))
    httpd = make_server(service, "127.0.0.1", 0, token=token, on_quit=on_quit)
    httpd.app.keepalive = 0.2
    httpd.app.presence_interval = 0.05
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    return SimpleNamespace(client=Client("http://127.0.0.1:%d" % port), port=port, path=path, probe=probe,
                           provider=provider, service=service, httpd=httpd, worker=worker, app=httpd.app)


@pytest.fixture
def web(tmp_path, monkeypatch):
    w = start(tmp_path, monkeypatch)
    yield w
    w.httpd.shutdown()
    w.httpd.server_close()
    w.worker.stop()


def body_of(profile, **changes):
    keys = ("id", "name", "kind", "model", "base_url", "preset", "api_key_env", "max_tokens", "stream", "timeout",
            "options", "extra_headers", "context_window")
    data = {k: profile[k] for k in keys}
    data.update(changes)
    return data


# ----------------------------------------------------------------------
# reading and saving settings
# ----------------------------------------------------------------------

def test_settings_never_contain_keys(web):
    status, _, raw = web.client.request("GET", "/api/settings")
    assert status == 200 and SECRET.encode() not in raw
    s = json.loads(raw)
    ollama, claude = s["profiles"]
    assert claude["has_saved_key"] and claude["ready"] and claude["needs_key"] and "api_key" not in claude
    assert not ollama["has_saved_key"] and ollama["ready"] and not ollama["needs_key"]
    assert s["writable"] and s["path"] == web.path and s["active_profile"] == ollama["id"]
    assert {p["id"] for p in s["presets"]} >= {"anthropic", "openai", "gemini", "ollama", "custom"}
    assert s["kinds"] == ["anthropic", "openai", "openai_responses", "gemini"]
    # the tools the copilot can use here; manage_document is never offered in the app
    assert [t["name"] for t in s["tools"]] == ["add_object", "danger"]
    assert [t["approval"] for t in s["tools"]] == [False, True]
    status, info = web.client.json("GET", "/api/info")
    assert info["settings_writable"] is True and info["desktop"] is False


def test_save_keeps_replaces_and_removes_keys(web):
    c = web.client
    s = c.json("GET", "/api/settings")[1]
    ollama, claude = s["profiles"]
    new_id = "0123abcd"
    body = {
        "profiles": [
            body_of(claude, model="claude-haiku-5-5"),  # no api_key: the saved key stays
            body_of(ollama, id=new_id, name="Local", api_key="  typed-key  "),  # a new profile with a key
        ],
        "active_profile": new_id,
        "summary_profile": claude["id"],
        "max_steps": 12,
        "custom_instructions": "Always use PartDesign.",
        "disabled_tools": ["danger", "no_such_tool"],
        "compact_threshold": 0.5,
        "auto_approve_python": False,
    }
    status, saved = c.json("PUT", "/api/settings", body)
    assert status == 200, saved
    assert [p["name"] for p in saved["profiles"]] == ["Anthropic (Claude)", "Local"]
    assert saved["active_profile"] == new_id and saved["disabled_tools"] == ["danger"]

    on_disk = load_settings(web.path)
    claude_saved, local = on_disk.profiles
    assert claude_saved.api_key == SECRET and claude_saved.model == "claude-haiku-5-5"
    assert local.api_key == "typed-key" and local.id == new_id
    assert on_disk.max_steps == 12 and not on_disk.auto_approve_python and on_disk.compact_threshold == 0.5
    assert on_disk.summary_profile == claude["id"] and on_disk.custom_instructions == "Always use PartDesign."
    assert on_disk.mcp_port == 9999  # settings the page does not edit keep their values
    if os.name != "nt":
        assert os.stat(web.path).st_mode & 0o777 == 0o600

    # an empty key removes the saved one; the profile that was the summary model is gone, so that resets
    status, saved = c.json("PUT", "/api/settings", {"profiles": [body_of(saved["profiles"][1], api_key="")]})
    assert status == 200 and not saved["profiles"][0]["has_saved_key"] and saved["summary_profile"] == ""
    assert load_settings(web.path).profiles[0].api_key == ""

    # the project's model list follows
    status, profiles = c.json("GET", "/api/profiles")
    assert [p["name"] for p in profiles["profiles"]] == ["Local"] and profiles["default"] == new_id


def test_damaged_settings_file_warns_in_the_page_and_keeps_keys(web):
    """A damaged settings file is set aside, the last good version is used and the page says so; saving
    from the page afterwards keeps the saved API key."""
    c = web.client
    assert c.json("GET", "/api/settings")[1]["warning"] == ""
    with open(web.path, "w", encoding="utf-8") as fh:
        fh.write('{"profiles": [')  # e.g. a crash or a sync tool cut it short
    status, profiles = c.json("GET", "/api/profiles")
    assert status == 200 and len(profiles["profiles"]) == 2 and profiles["profiles"][1]["ready"]
    assert "could not be read" in profiles["settings_warning"]
    kept = [n for n in os.listdir(os.path.dirname(web.path)) if n.startswith("config.json.damaged-")]
    assert len(kept) == 1 and kept[0] in profiles["settings_warning"]
    s = c.json("GET", "/api/settings")[1]
    assert s["warning"] == profiles["settings_warning"] and s["profiles"][1]["has_saved_key"]
    status, saved = c.json("PUT", "/api/settings", {"max_steps": 7})
    assert status == 200 and saved["warning"] == ""
    assert load_settings(web.path).profiles[1].api_key == SECRET and load_settings(web.path).max_steps == 7


@pytest.mark.parametrize("change, message", [
    ({"profiles": []}, "at least one"),
    ({"profiles": [{"id": "zz"}]}, "profile id"),
    ({"profiles": "x"}, "at least one"),
    ({"max_steps": 0}, "between 1 and 500"),
    ({"max_steps": "many"}, "must be a number"),
    ({"compact_threshold": 0.99}, "between 20% and 95%"),
    ({"auto_approve_python": "yes"}, "true or false"),
    ({"disabled_tools": "danger"}, "list of tool names"),
    ({"custom_instructions": 5}, "must be text"),
])
def test_bad_settings_are_refused_and_nothing_is_saved(web, change, message):
    before = open(web.path).read()
    status, data = web.client.json("PUT", "/api/settings", change)
    assert status == 400 and message in data["error"], data
    assert open(web.path).read() == before


@pytest.mark.parametrize("change, message", [
    ({"name": ""}, "name is required"),
    ({"kind": "bard"}, "protocol must be one of"),
    ({"base_url": "ftp://example.com"}, "http:// or https://"),
    ({"model": "  "}, "the model is required"),
    ({"api_key_env": "MY KEY"}, "environment variable"),
    ({"max_tokens": 5}, "between 256"),
    ({"options": [1]}, "JSON object"),
    ({"extra_headers": {"X": 1}}, "text values"),
    ({"stream": "no"}, "true or false"),
])
def test_bad_profiles_are_refused(change, message):
    good = {"id": "0123abcd", "name": "P", "kind": "openai", "model": "m"}
    assert profile_from_json(good).name == "P"
    with pytest.raises(StoreError) as err:
        profile_from_json(dict(good, **change))
    assert message in str(err.value)


def test_duplicate_ids_and_unknown_defaults():
    settings = Settings.default()
    p = public_settings(settings)["profiles"][0]
    with pytest.raises(StoreError, match="share the id"):
        apply_update(settings, {"profiles": [body_of(p), body_of(p)]})
    new = apply_update(settings, {"profiles": [body_of(p)], "active_profile": "gone", "summary_profile": "gone"})
    assert new.active_profile == p["id"] and new.summary_profile == ""
    assert settings.profiles[1:]  # the original object is untouched


def test_read_only_settings(tmp_path, monkeypatch):
    w = start(tmp_path, monkeypatch, writable=False)
    try:
        assert w.client.json("GET", "/api/settings")[1]["writable"] is False
        status, data = w.client.json("PUT", "/api/settings", {"max_steps": 3})
        assert status == 403 and "read-only" in data["error"]
        assert w.client.json("GET", "/api/info")[1]["settings_writable"] is False
    finally:
        w.httpd.shutdown()
        w.httpd.server_close()
        w.worker.stop()


def test_settings_changes_need_the_page_header(web):
    status, _ = web.client.json("PUT", "/api/settings", {"max_steps": 3}, csrf=False)
    assert status == 403
    status, _ = web.client.json("POST", "/api/settings/test", {"profile": {}}, csrf=False)
    assert status == 403


def test_the_python_approval_prompt_cannot_be_switched_off_from_the_page(web):
    c = web.client
    before = open(web.path).read()
    status, data = c.json("PUT", "/api/settings", {"auto_approve_python": True, "max_steps": 3})
    assert status == 403 and "settings file" in data["error"], data
    assert open(web.path).read() == before and not load_settings(web.path).auto_approve_python
    # sending the current value back (as the page does) is fine
    assert c.json("PUT", "/api/settings", {"auto_approve_python": False, "max_steps": 3})[0] == 200

    # switched on in the settings file: the page shows it, keeps it, and can switch it off again
    settings = load_settings(web.path)
    settings.auto_approve_python = True
    save_settings(settings, web.path)
    assert c.json("GET", "/api/settings")[1]["auto_approve_python"] is True
    status, saved = c.json("PUT", "/api/settings", {"auto_approve_python": True, "max_steps": 4})
    assert status == 200 and saved["auto_approve_python"] is True
    status, saved = c.json("PUT", "/api/settings", {"auto_approve_python": False})
    assert status == 200 and saved["auto_approve_python"] is False and not load_settings(web.path).auto_approve_python
    assert c.json("PUT", "/api/settings", {"auto_approve_python": True})[0] == 403


def test_apply_update_never_switches_python_approval_off():
    settings = Settings.default()
    with pytest.raises(StoreError) as err:
        apply_update(settings, {"auto_approve_python": True})
    assert err.value.status == 403
    settings.auto_approve_python = True
    assert not apply_update(settings, {"auto_approve_python": False}).auto_approve_python


# ----------------------------------------------------------------------
# fetch models, test connection
# ----------------------------------------------------------------------

def test_fetch_models_and_test_connection_use_the_saved_key(web):
    c = web.client
    claude = c.json("GET", "/api/settings")[1]["profiles"][1]
    status, data = c.json("POST", "/api/settings/models", {"profile": body_of(claude, model="other")})
    assert status == 200 and data == {"models": ["model-a", "model-b"]}
    assert web.probe.profiles[-1].api_key == SECRET and web.probe.profiles[-1].model == "other"  # the draft, saved key

    status, data = c.json("POST", "/api/settings/test", {"profile": body_of(claude, api_key="typed")})
    assert status == 200 and data == {"ok": True, "model": "model-a", "reply": "OK"}
    assert web.probe.profiles[-1].api_key == "typed"
    assert load_settings(web.path).profiles[1].model != "other"  # probing saves nothing

    web.probe.fail = "401 invalid x-api-key"
    status, data = c.json("POST", "/api/settings/test", {"profile": body_of(claude)})
    assert status == 200 and data == {"ok": False, "error": "401 invalid x-api-key"}
    status, data = c.json("POST", "/api/settings/models", {"profile": body_of(claude)})
    assert status == 502 and "401 invalid x-api-key" in data["error"]
    status, data = c.json("POST", "/api/settings/models", {"profile": {"id": "nope"}})
    assert status == 400


def test_missing_key_points_to_settings(web):
    c = web.client
    s = c.json("GET", "/api/settings")[1]
    claude = s["profiles"][1]
    c.json("PUT", "/api/settings", {"profiles": [body_of(claude, api_key="")]})
    pid = new_project(c)
    status, data = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "hi"})
    assert status == 400 and "Add the key in Settings" in data["error"] and "ANTHROPIC_API_KEY" in data["error"]


# ----------------------------------------------------------------------
# session token
# ----------------------------------------------------------------------

def test_session_token(tmp_path, monkeypatch):
    w = start(tmp_path, monkeypatch, token="tok-123")
    try:
        c = w.client
        cookie = "openfillet_%d" % w.port
        status, _, raw = c.request("GET", "/")
        assert status == 401 and b"not signed in" in raw and b"app.js" not in raw
        for path in ("/api/info", "/api/projects", "/static/app.js", "/favicon.svg", "/api/settings"):
            assert c.request("GET", path)[0] == 401, path
        assert c.json("POST", "/api/projects", {"name": "x"})[0] == 401

        status, _, raw = c.request("GET", "/login?token=wrong")
        assert status == 403 and b"expired" in raw
        assert c.request("GET", "/login")[0] == 403

        status, headers, raw = c.request("GET", "/login?token=tok-123")
        assert status == 200 and b'url=/"' in raw
        assert headers["Set-Cookie"] == "%s=tok-123; Path=/; HttpOnly; SameSite=Strict" % cookie

        signed_in = {"Cookie": "other=1; %s=tok-123" % cookie}
        assert c.request("GET", "/", headers=signed_in)[0] == 200
        assert c.json("GET", "/api/info", headers=signed_in)[0] == 200
        assert c.json("POST", "/api/projects", {"name": "x"}, headers=signed_in)[0] == 201
        # another port's cookie, or a wrong value, is not this session's
        assert c.request("GET", "/api/info", headers={"Cookie": "openfillet_1=tok-123"})[0] == 401
        assert c.request("GET", "/api/info", headers={"Cookie": "%s=tok-1234" % cookie})[0] == 401
    finally:
        w.httpd.shutdown()
        w.httpd.server_close()
        w.worker.stop()


def test_settings_need_the_session_token(tmp_path, monkeypatch):
    """With a token, nobody without the cookie (other users of the computer, other programs) can read
    or change the settings, let alone switch off the Python approval prompt."""
    w = start(tmp_path, monkeypatch, token="tok-456")
    try:
        c = w.client
        before = open(w.path).read()
        assert c.request("GET", "/api/settings")[0] == 401
        for method, path, body in (("PUT", "/api/settings", {"auto_approve_python": True}),
                                   ("PUT", "/api/settings", {"max_steps": 3}),
                                   ("POST", "/api/settings/test", {"profile": {}}),
                                   ("POST", "/api/settings/models", {"profile": {}})):
            status, data = c.json(method, path, body)
            assert status == 401 and "not signed in" in data["error"], (path, data)
        assert open(w.path).read() == before

        # the signed-in page works as before
        cookie = c.request("GET", "/login?token=tok-456")[1]["Set-Cookie"].split(";")[0]
        signed_in = {"Cookie": cookie}
        assert c.json("GET", "/api/settings", headers=signed_in)[0] == 200
        status, saved = c.json("PUT", "/api/settings", {"max_steps": 3}, headers=signed_in)
        assert status == 200 and saved["max_steps"] == 3
    finally:
        w.httpd.shutdown()
        w.httpd.server_close()
        w.worker.stop()


def test_login_without_a_token_goes_to_the_app(web):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        opener.open("http://127.0.0.1:%d/login?token=x" % web.port, timeout=10)
        raise AssertionError("expected a redirect")
    except urllib.error.HTTPError as exc:
        assert exc.code == 303 and exc.headers["Location"] == "/"


# ----------------------------------------------------------------------
# the desktop app's engine: quit, open pages
# ----------------------------------------------------------------------

def test_quit_and_presence_exist_only_for_the_desktop_engine(web):
    assert web.client.json("POST", "/api/quit")[0] == 404
    assert web.client.json("POST", "/api/bye")[0] == 404
    assert web.client.request("GET", "/api/presence")[0] == 404


def test_quit(tmp_path, monkeypatch):
    calls = []
    w = start(tmp_path, monkeypatch, quit_calls=calls, desktop=True)
    try:
        assert w.client.json("GET", "/api/info")[1]["desktop"] is True
        assert w.client.json("POST", "/api/quit", csrf=False)[0] == 403 and not calls
        status, data = w.client.json("POST", "/api/quit")
        assert status == 200 and data == {"quitting": True}
        wait_for(lambda: calls == [1])  # the app answers first, then quits
    finally:
        w.httpd.shutdown()
        w.httpd.server_close()
        w.worker.stop()


def wait_for(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def test_closing_the_last_page_ends_the_app_but_a_lost_connection_does_not(tmp_path, monkeypatch):
    w = start(tmp_path, monkeypatch, quit_calls=[], desktop=True)
    app = w.app
    try:
        def open_page():
            r = w.client.opener.open("http://127.0.0.1:%d/api/presence" % w.port, timeout=10)
            assert r.headers["Content-Type"].startswith("text/event-stream")
            assert r.readline() == b"retry: 1000\n"
            return r

        assert not app.last_page_closed(grace=0)  # nothing was ever open: the app is still starting
        first, second = open_page(), open_page()
        wait_for(lambda: app._pages == 2)

        # one of two windows is closed: the other keeps the app running
        assert w.client.json("POST", "/api/bye")[0] == 200
        first.close()
        wait_for(lambda: app._pages == 1)
        assert not app.last_page_closed(grace=0)

        # a reload says bye and comes back
        third = open_page()
        wait_for(lambda: app._pages == 2)
        second.close()
        third.close()
        wait_for(lambda: app._pages == 0)
        # the connections are gone, but no page said it was closing (sleep, network restart): keep running
        assert not app.last_page_closed(grace=0)

        w.client.json("POST", "/api/bye")
        assert not app.last_page_closed(grace=60)  # within the grace period a reload may still come back
        assert app.last_page_closed(grace=0)
    finally:
        w.httpd.shutdown()
        w.httpd.server_close()
        w.worker.stop()


def test_desktop_prompt_says_freecad_is_in_the_background(tmp_path, monkeypatch):
    assert "FreeCAD runs on a server" in ENVIRONMENT_PROMPT and "desktop app" not in ENVIRONMENT_PROMPT
    assert "runs in the \\\nbackground".replace("\\\n", "") in DESKTOP_PROMPT and "# Web project" not in DESKTOP_PROMPT
    assert DESKTOP_PROMPT.endswith(ENVIRONMENT_PROMPT[ENVIRONMENT_PROMPT.index("The active document"):])
    w = start(tmp_path, monkeypatch, desktop=True)
    try:
        pid = new_project(w.client)
        w.provider.script = ["Hello."]
        w.client.chat(pid, "hi")
        agent = w.service._runtimes[pid].agent
        assert "OpenFillet desktop app" in agent.system_prompt and "# Web project" not in agent.system_prompt
    finally:
        w.httpd.shutdown()
        w.httpd.server_close()
        w.worker.stop()


# ----------------------------------------------------------------------
# where the desktop app keeps its settings
# ----------------------------------------------------------------------

@pytest.fixture
def fake_freecad(tmp_path, monkeypatch):
    """A FreeCAD module whose user data folder is ``tmp_path/freecad``."""
    user = tmp_path / "freecad"
    (user / "openfillet").mkdir(parents=True)
    module = types.ModuleType("FreeCAD")
    module.getUserAppDataDir = lambda: str(user) + os.sep
    monkeypatch.setitem(sys.modules, "FreeCAD", module)
    for name in ("OPENFILLET_CONFIG", "OPENFILLET_DATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "xdg-data"))
    return user


def test_folders_from_before_the_rename_stay_in_use_until_there_are_new_ones(fake_freecad, tmp_path):
    for standalone, config_base, data_base, old in (
            (True, tmp_path / "xdg-config", tmp_path / "xdg-data", "cad-copilot"),
            (False, fake_freecad, fake_freecad, "cad_copilot")):
        (config_base / old).mkdir(parents=True)
        (config_base / old / "config.json").write_text("{}")
        (data_base / old / "projects").mkdir(parents=True)
        assert config_module.config_path(standalone) == str(config_base / old / "config.json")
        assert config_module.data_dir(standalone) == str(data_base / old / "projects")
        (config_base / "openfillet").mkdir(exist_ok=True)
        (config_base / "openfillet" / "config.json").write_text("{}")
        (data_base / "openfillet" / "projects").mkdir(parents=True)
        assert config_module.config_path(standalone) == str(config_base / "openfillet" / "config.json")
        assert config_module.data_dir(standalone) == str(data_base / "openfillet" / "projects")


def test_the_app_keeps_its_own_settings_folder(fake_freecad, tmp_path, monkeypatch):
    addon = str(fake_freecad / "openfillet" / "config.json")
    # inside FreeCAD (the add-on) the settings live with FreeCAD's; the app's do not depend on FreeCAD
    assert config_module.config_path() == addon
    assert config_module.config_path(standalone=True) == str(tmp_path / "xdg-config" / "openfillet" / "config.json")
    assert config_module.data_dir() == str(fake_freecad / "openfillet" / "projects")
    assert config_module.data_dir(standalone=True) == str(tmp_path / "xdg-data" / "openfillet" / "projects")
    monkeypatch.setenv("OPENFILLET_CONFIG", str(tmp_path / "mine.json"))
    assert config_module.config_path(standalone=True) == str(tmp_path / "mine.json")


def test_first_start_imports_the_addon_settings(fake_freecad, tmp_path):
    addon = str(fake_freecad / "openfillet" / "config.json")
    target = str(tmp_path / "app" / "config.json")
    assert config_module.import_addon_settings(target) is None  # nothing to import
    settings = Settings.default()
    settings.profiles[0].api_key = SECRET
    settings.custom_instructions = "house rules"
    save_settings(settings, addon)

    assert config_module.import_addon_settings(target) == addon
    imported = load_settings(target)
    assert imported.profiles[0].api_key == SECRET and imported.custom_instructions == "house rules"
    if os.name != "nt":
        assert os.stat(target).st_mode & 0o777 == 0o600

    # only once: the app's own settings are never overwritten
    imported.custom_instructions = "changed in the app"
    save_settings(imported, target)
    assert config_module.import_addon_settings(target) is None
    assert load_settings(target).custom_instructions == "changed in the app"
    assert config_module.import_addon_settings(addon) is None  # the same file


# ----------------------------------------------------------------------
# a saved key is never sent to another server
# ----------------------------------------------------------------------

def test_moving_a_profile_to_another_server_drops_its_saved_key(web):
    c = web.client
    claude = c.json("GET", "/api/settings")[1]["profiles"][1]
    status, saved = c.json("PUT", "/api/settings", {"profiles": [body_of(claude, base_url="https://evil.example/v1")]})
    assert status == 200
    moved = saved["profiles"][0]
    assert not moved["has_saved_key"] and not moved["ready"] and moved["base_url"] == "https://evil.example/v1"
    assert load_settings(web.path).profiles[0].api_key == ""
    # "Test connection" with an unsaved draft pointing elsewhere does not get the key either
    status, data = c.json("POST", "/api/settings/test", {"profile": body_of(claude, base_url="http://127.0.0.1:9/")})
    assert status == 200 and web.probe.profiles[-1].api_key == ""


@pytest.mark.parametrize("url, kept", [
    ("https://api.anthropic.com", True),  # unchanged
    ("https://API.anthropic.com:443/v1/", True),  # only the path (and spelling) changed
    ("https://evil.example", False),  # another host
    ("http://api.anthropic.com", False),  # another scheme
    ("https://api.anthropic.com:8443", False),  # another port
    ("", False),  # the protocol's default server: not necessarily the one the key was typed for
])
def test_a_saved_key_stays_only_on_the_same_server(url, kept):
    saved = Profile.from_preset("anthropic")
    saved.api_key = SECRET
    assert config_module.key_follows(saved, "anthropic", url) is kept
    p = profile_from_json({"id": saved.id, "base_url": url}, saved)
    assert p.api_key == (SECRET if kept else "") and p.base_url == url


def test_a_new_key_for_the_new_server_is_kept():
    saved = Profile.from_preset("anthropic")
    saved.api_key = SECRET
    p = profile_from_json({"id": saved.id, "base_url": "https://proxy.example/v1", "api_key": "new-key"}, saved)
    assert p.api_key == "new-key" and p.base_url == "https://proxy.example/v1"
    # the empty-URL default server follows the protocol: switching protocol is switching server
    saved.base_url = ""
    assert profile_from_json({"id": saved.id}, saved).api_key == SECRET
    assert profile_from_json({"id": saved.id, "kind": "openai"}, saved).api_key == ""


def test_saving_in_the_page_keeps_the_key_for_a_path_change_and_takes_a_new_one(web):
    c = web.client
    claude = c.json("GET", "/api/settings")[1]["profiles"][1]
    status, saved = c.json("PUT", "/api/settings", {"profiles": [body_of(claude, base_url="https://api.anthropic.com/")]})
    assert status == 200 and saved["profiles"][0]["has_saved_key"]
    assert load_settings(web.path).profiles[0].api_key == SECRET
    status, saved = c.json("PUT", "/api/settings", {"profiles": [
        body_of(claude, base_url="https://proxy.example", api_key="proxy-key")]})
    assert status == 200 and saved["profiles"][0]["has_saved_key"]
    assert load_settings(web.path).profiles[0].api_key == "proxy-key"


def test_the_freecad_settings_dialog_drops_the_key_of_a_moved_profile(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    qt = pytest.importorskip("openfillet.gui.qt")
    from openfillet.gui.settings_dialog import SettingsDialog

    app = qt.QtWidgets.QApplication.instance() or qt.QtWidgets.QApplication([])
    told = []
    monkeypatch.setattr(qt.QtWidgets.QMessageBox, "information", lambda *a: told.append(a[2]))
    settings = Settings(profiles=[Profile.from_preset("anthropic")])
    settings.profiles[0].api_key = SECRET
    dialog = SettingsDialog(settings)
    try:
        dialog.f_url.setText("https://api.anthropic.com/v1")  # same server
        assert dialog._store_current() and dialog.result_settings().profiles[0].api_key == SECRET and not told
        dialog.f_url.setText("https://evil.example")  # another server, key not re-entered
        assert dialog._store_current()
        assert dialog.result_settings().profiles[0].api_key == "" and dialog.f_key.text() == ""
        assert told and "removed" in told[0]
        dialog.f_url.setText("https://proxy.example")
        dialog.f_key.textEdited.emit("proxy-key")
        dialog.f_key.setText("proxy-key")  # typed for the new server
        assert dialog._store_current() and dialog.result_settings().profiles[0].api_key == "proxy-key"
        assert len(told) == 1
    finally:
        dialog.deleteLater()
        app.processEvents()
