"""API keys in the system's secure storage (keystore.py): the settings file keeps only references, keys
already in a settings file move into the store, and the file is only a fallback. The macOS and Windows
backends are tested against stubs of `security` and advapi32; the Linux backend also against a real
Secret Service (secret-tool, a D-Bus session and gnome-keyring) when those are installed."""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import textwrap

import pytest

from openfillet import config as config_module
from openfillet import keystore
from openfillet.config import Settings, load_settings, save_settings
from openfillet.web.settings import public_settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET = "sk-ant-api03-SECRET0123456789"


class MemoryBackend(keystore.Backend):
    name = "memory"
    label = "test keyring"

    def __init__(self, fail_set=False):
        self.items = {}
        self.calls = []
        self.fail_set = fail_set

    def slot(self, account):
        return account if self.service == keystore.SERVICE else "%s:%s" % (self.service, account)

    def get(self, account):
        self.calls.append(("get", account))
        return self.items.get(self.slot(account))

    def set(self, account, secret, label=""):
        self.calls.append(("set", account))
        if self.fail_set:
            raise keystore.KeystoreError("the keyring is locked")
        self.items[self.slot(account)] = secret

    def delete(self, account):
        self.calls.append(("delete", account))
        self.items.pop(self.slot(account), None)


@pytest.fixture
def ring():
    backend = MemoryBackend()
    previous = keystore.set_backend(backend)
    yield backend
    keystore.set_backend(previous)


def settings_with_key(key=SECRET):
    s = Settings.default()
    s.profiles[0].api_key = key
    return s


def read(path):
    with open(path) as fh:
        return json.load(fh)


def test_keys_go_to_the_store_and_the_file_keeps_a_reference(tmp_path, ring):
    path = str(tmp_path / "config.json")
    s = settings_with_key()
    saved = save_settings(s, path)
    assert saved == path and saved.key_notes == []
    text = open(path).read()
    assert SECRET not in text
    data = json.loads(text)
    pid = s.profiles[0].id
    assert data["profiles"][0]["api_key"] == "" and set(data["key_store"]["profiles"]) == {pid}
    assert ring.items == {keystore.account(pid, path): SECRET}
    assert s.profiles[0].api_key == SECRET  # the settings in memory keep it
    loaded = load_settings(path)
    assert loaded.profiles[0].api_key == SECRET and loaded.profiles[0].has_key


def test_saving_again_does_not_rewrite_the_store_until_the_key_changes(tmp_path, ring):
    path = str(tmp_path / "config.json")
    save_settings(settings_with_key(), path)
    keystore.set_backend(ring)  # a new process: empty cache
    loaded = load_settings(path)
    ring.calls.clear()
    save_settings(loaded, path)
    assert [c for c in ring.calls if c[0] == "set"] == []
    loaded.profiles[0].api_key = "sk-new"
    save_settings(loaded, path)
    assert list(ring.items.values()) == ["sk-new"]
    assert load_settings(path).profiles[0].api_key == "sk-new"


def test_removed_keys_and_profiles_are_deleted_from_the_store(tmp_path, ring):
    path = str(tmp_path / "config.json")
    s = settings_with_key()
    s.profiles[1].api_key = "sk-openai"
    save_settings(s, path)
    assert len(ring.items) == 2
    s.profiles[0].api_key = ""
    s.profiles = s.profiles[:1] + s.profiles[2:]  # drops the OpenAI profile
    save_settings(s, path)
    assert ring.items == {} and "key_store" not in read(path)


def saved_before_the_rename(path, ring):
    save_settings(settings_with_key(), path)
    ring.items = {"cad-copilot:" + account: key for account, key in ring.items.items()}
    keystore.set_backend(ring)  # a new process: empty cache


def test_keys_saved_under_the_former_name_are_found_and_replaced(tmp_path, ring):
    path = str(tmp_path / "config.json")
    saved_before_the_rename(path, ring)
    loaded = load_settings(path)
    assert loaded.profiles[0].api_key == SECRET
    loaded.profiles[0].api_key = "sk-new"
    save_settings(loaded, path)
    assert ring.items == {keystore.account(loaded.profiles[0].id, path): "sk-new"}  # no old copy left behind


def test_removing_a_key_saved_under_the_former_name_deletes_it(tmp_path, ring):
    path = str(tmp_path / "config.json")
    saved_before_the_rename(path, ring)
    loaded = load_settings(path)
    loaded.profiles[0].api_key = ""
    save_settings(loaded, path)
    assert ring.items == {}


def test_the_former_store_is_the_same_one_under_the_old_name():
    calls = []
    run = lambda args, **kw: (calls.append(args), (44, "", ""))[1]
    assert keystore.MacKeychain(run).former().get("a") is None and "cad-copilot" in calls[-1]
    assert keystore.MacKeychain(run).get("a") is None and "openfillet" in calls[-1]
    assert keystore.WindowsCredentials(api=object()).former().target("a") == "cad-copilot:a"


def test_plaintext_keys_move_into_the_store_on_first_start(tmp_path, ring):
    path = str(tmp_path / "config.json")
    s = settings_with_key()
    with open(path, "w") as fh:  # as written by an earlier version
        json.dump(s.to_dict(), fh)
    loaded = load_settings(path)
    assert loaded.profiles[0].api_key == SECRET
    assert SECRET not in open(path).read()
    assert list(ring.items.values()) == [SECRET]
    if os.name == "posix":
        assert oct(os.stat(path).st_mode & 0o777) == "0o600"


def test_without_a_store_keys_stay_in_the_owner_only_file_and_settings_say_so(tmp_path):
    keystore.set_backend(None)
    path = str(tmp_path / "config.json")
    save_settings(settings_with_key(), path)
    assert read(path)["profiles"][0]["api_key"] == SECRET and "key_store" not in read(path)
    status = keystore.status()
    assert status["backend"] == "file" and not status["secure"] and "settings file" in status["note"]
    page = public_settings(load_settings(path))
    assert page["key_storage"]["secure"] is False and SECRET not in json.dumps(page)


def test_a_store_that_refuses_leaves_the_key_in_the_file_and_tells(tmp_path):
    failing = MemoryBackend(fail_set=True)
    previous = keystore.set_backend(failing)
    try:
        path = str(tmp_path / "config.json")
        saved = save_settings(settings_with_key(), path)
        assert read(path)["profiles"][0]["api_key"] == SECRET
        assert "locked" in saved.key_notes[0] and "stays in the settings file" in saved.key_notes[0]
        loaded = load_settings(path)  # does not ask the refusing store again in this process
        assert loaded.profiles[0].api_key == SECRET and loaded.key_notes
        assert [c for c in failing.calls if c[0] == "set"] == [("set", keystore.account(loaded.profiles[0].id, path))]
    finally:
        keystore.set_backend(previous)


def test_a_key_missing_from_the_store_is_reported_not_fatal(tmp_path, ring):
    path = str(tmp_path / "config.json")
    save_settings(settings_with_key(), path)
    ring.items.clear()
    keystore.set_backend(ring)
    loaded = load_settings(path)
    assert loaded.profiles[0].api_key == "" and "not found" in loaded.key_notes[0]


def test_each_settings_file_has_its_own_keys(tmp_path, ring, monkeypatch):
    addon = tmp_path / "freecad" / "openfillet" / "config.json"
    os.makedirs(str(addon.parent))
    save_settings(settings_with_key(), str(addon))
    monkeypatch.setattr(config_module, "_freecad_user_dir", lambda: str(tmp_path / "freecad"))
    app = str(tmp_path / "app" / "config.json")
    assert config_module.import_addon_settings(app) == str(addon)
    assert load_settings(app).profiles[0].api_key == SECRET
    assert len(ring.items) == 2 and SECRET not in open(app).read()


def test_the_page_never_gets_a_key_and_learns_where_keys_are(tmp_path, ring):
    path = str(tmp_path / "config.json")
    save_settings(settings_with_key(), path)
    page = public_settings(load_settings(path))
    assert SECRET not in json.dumps(page)
    assert page["profiles"][0]["has_saved_key"] and page["key_storage"]["label"] == "test keyring"
    assert page["key_storage"]["secure"]


def test_keyring_can_be_switched_off(monkeypatch):
    monkeypatch.setenv(keystore.ENV, "off")
    assert keystore.detect() is None


# ----------------------------------------------------------------------
# macOS: /usr/bin/security (stubbed)
# ----------------------------------------------------------------------

class Recorder:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, args, input_text=None, timeout=60.0):
        self.calls.append((args, input_text))
        return self.results.pop(0)


def test_keychain_commands_keep_the_key_off_the_command_line():
    run = Recorder([(0, "", ""), (0, SECRET + "\n", ""), (44, "", "not found"), (0, "", "")])
    kc = keystore.MacKeychain(run)
    kc.set("abc@1234", SECRET, "OpenFillet: Claude")
    args, stdin = run.calls[0]
    assert args == ["/usr/bin/security", "-i"] and SECRET not in " ".join(args)
    assert stdin == 'add-generic-password -U -s "openfillet" -a "abc@1234" -l "OpenFillet: Claude" -w "%s"\n' % SECRET
    assert kc.get("abc@1234") == SECRET
    assert run.calls[1][0] == ["/usr/bin/security", "find-generic-password", "-s", "openfillet", "-a", "abc@1234", "-w"]
    assert kc.get("other") is None
    kc.delete("abc@1234")
    assert run.calls[3][0][:2] == ["/usr/bin/security", "delete-generic-password"]
    with pytest.raises(keystore.KeystoreError):
        kc.set("x", 'with"quote', "")
    with pytest.raises(keystore.KeystoreError):
        keystore.MacKeychain(Recorder([(0, "", "security: SecKeychainItemCreate: denied")])).set("x", "k")


# ----------------------------------------------------------------------
# Windows: CredWriteW / CredReadW / CredDeleteW (a fake advapi32)
# ----------------------------------------------------------------------

class FakeAdvapi:
    """Behaves like advapi32's credential functions, taking the same ctypes arguments."""

    def __init__(self):
        self.vault = {}
        self.error = 0
        self.freed = 0

    def CredWriteW(self, pcred, flags):  # noqa: N802
        cred = pcred.contents
        assert cred.Type == keystore.CRED_TYPE_GENERIC and cred.Persist == keystore.CRED_PERSIST_LOCAL_MACHINE
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        self.vault[cred.TargetName] = (blob, cred.UserName, cred.Comment)
        return 1

    def CredReadW(self, target, kind, flags, ppcred):  # noqa: N802
        if target not in self.vault:
            self.error = keystore.ERROR_NOT_FOUND
            return 0
        blob = self.vault[target][0]
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = keystore.CREDENTIALW()
        cred.TargetName, cred.CredentialBlobSize = target, len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        self._keep = (buf, cred)
        ppcred[0] = ctypes.pointer(cred)
        return 1

    def CredFree(self, p):  # noqa: N802
        self.freed += 1

    def CredDeleteW(self, target, kind, flags):  # noqa: N802
        if self.vault.pop(target, None) is None:
            self.error = keystore.ERROR_NOT_FOUND
            return 0
        return 1


def test_windows_credentials_round_trip_through_the_ctypes_structures():
    api = FakeAdvapi()
    wc = keystore.WindowsCredentials(api, last_error=lambda: api.error)
    key = "sk-ünïcode-0123"
    wc.set("abc@1234", key, "OpenFillet: Claude")
    blob, user, comment = api.vault["openfillet:abc@1234"]
    assert blob == key.encode("utf-16-le") and user == "abc@1234" and comment == "OpenFillet: Claude"
    assert wc.get("abc@1234") == key and api.freed == 1
    assert wc.get("missing") is None
    wc.delete("abc@1234")
    wc.delete("abc@1234")  # already gone: fine
    api.error = 5
    api.CredReadW = lambda *a: 0
    with pytest.raises(keystore.KeystoreError):
        wc.get("abc@1234")


# ----------------------------------------------------------------------
# Linux: secret-tool
# ----------------------------------------------------------------------

def test_secret_tool_commands_take_the_key_on_stdin():
    run = Recorder([(0, "", ""), (0, SECRET, ""), (1, "", ""), (1, "", "Cannot autolaunch D-Bus"), (0, "", "")])
    st = keystore.SecretService("secret-tool", run)
    st.set("abc@1234", SECRET, "OpenFillet: Claude")
    args, stdin = run.calls[0]
    assert args == ["secret-tool", "store", "--label=OpenFillet: Claude", "service", "openfillet",
                    "account", "abc@1234"] and stdin == SECRET
    assert st.get("abc@1234") == SECRET
    assert st.get("missing") is None
    with pytest.raises(keystore.KeystoreError):
        st.get("abc@1234")
    st.delete("abc@1234")
    assert run.calls[-1][0][:2] == ["secret-tool", "clear"]
    assert not keystore.SecretService("secret-tool", Recorder([(1, "", "no bus")])).probe()
    assert keystore.SecretService("secret-tool", Recorder([(1, "", "")])).probe()


_REAL = all(shutil.which(t) for t in ("secret-tool", "dbus-run-session", "gnome-keyring-daemon"))


@pytest.mark.skipif(not _REAL or not sys.platform.startswith("linux"),
                    reason="needs secret-tool, dbus-run-session and gnome-keyring")
def test_real_secret_service(tmp_path):
    """Settings saved and loaded through a real gnome-keyring in a private D-Bus session."""
    script = tmp_path / "run.sh"
    check = tmp_path / "check.py"
    home = tmp_path / "home"
    check.write_text(textwrap.dedent("""
        import json, os, sys
        sys.path.insert(0, %r)
        from openfillet import keystore
        from openfillet.config import Settings, load_settings, save_settings
        backend = keystore.backend()
        assert isinstance(backend, keystore.SecretService), backend
        path = os.path.join(%r, "config.json")
        s = Settings.default()
        s.profiles[0].api_key = %r
        save_settings(s, path)
        assert %r not in open(path).read()
        keystore.reset()  # a new start: nothing cached
        loaded = load_settings(path)
        assert loaded.profiles[0].api_key == %r, loaded.key_notes
        account = keystore.account(s.profiles[0].id, path)
        assert keystore.SecretService().get(account) == %r
        loaded.profiles[0].api_key = ""
        save_settings(loaded, path)
        assert keystore.SecretService().get(account) is None
        print("REAL-OK", backend.label)
    """ % (ROOT, str(tmp_path), SECRET, SECRET, SECRET, SECRET)))
    script.write_text(textwrap.dedent("""\
        #!/bin/sh
        export HOME=%(home)s XDG_DATA_HOME=%(home)s/data XDG_RUNTIME_DIR=%(home)s/run
        mkdir -p "$XDG_DATA_HOME" "$XDG_RUNTIME_DIR"; chmod 700 "$XDG_RUNTIME_DIR"
        eval $(printf 'pw\\n' | gnome-keyring-daemon --unlock --components=secrets --daemonize 2>/dev/null)
        sleep 0.5
        OPENFILLET_KEYRING= exec %(python)s %(check)s
    """ % {"home": home, "python": sys.executable, "check": check}))
    script.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in ("DBUS_SESSION_BUS_ADDRESS", "OPENFILLET_KEYRING")}
    proc = subprocess.run(["dbus-run-session", "--", str(script)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=120, env=env)
    assert "REAL-OK" in proc.stdout, proc.stdout + proc.stderr
