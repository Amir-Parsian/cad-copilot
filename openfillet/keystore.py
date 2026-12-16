"""API keys in the operating system's secure storage.

* macOS: the login Keychain, through ``/usr/bin/security``;
* Windows: the Credential Manager, through ``CredWriteW`` / ``CredReadW`` / ``CredDeleteW`` (``ctypes``);
* Linux and other Unix: the Secret Service (GNOME Keyring, KWallet, KeePassXC), through libsecret's
  ``secret-tool`` command, when it is installed and a keyring is running.

Standard library only. When none of these is available, keys stay in the settings file as before
(written with owner-only permissions), and Settings says so: that file is only a fallback.
``OPENFILLET_KEYRING=off`` chooses the file on purpose (for example on a headless server).

How the settings file refers to stored keys: ``save_settings`` moves each profile's key into the
store and writes ``"api_key": ""`` plus a reference under ``"key_store"`` (the backend and a revision
per profile id); ``load_settings`` fills the keys back in. Keys already in a settings file are moved
into the store the first time the settings are loaded (see ``config.load_settings``).

Each key is stored under the service name ``openfillet`` and an account made of the profile id and
a short hash of the settings file's path, so the add-on, the desktop app and a CLI ``--config`` keep
separate keys.
"""

from __future__ import annotations

import copy
import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

SERVICE = "openfillet"
OLD_SERVICE = "cad-copilot"  # the project's name until 0.1.0: keys saved then are still found
ENV = "OPENFILLET_KEYRING"  # "off" (or "file", "none"): keep keys in the settings file
FILE_NOTE = ("No secure key storage was found on this system, so API keys are saved in the settings file, "
             "readable only by your user account.")
LINUX_HINT = " On Linux, install libsecret's secret-tool (package libsecret-tools or libsecret) and run a keyring."


class KeystoreError(Exception):
    """The secure store could not save, read or delete a key."""


class Backend:
    name = ""
    label = ""
    service = SERVICE

    def former(self) -> "Backend":
        """This store, for the keys saved under the project's former name."""
        other = copy.copy(self)
        other.service = OLD_SERVICE
        return other

    def get(self, account: str) -> Optional[str]:
        raise NotImplementedError

    def set(self, account: str, secret: str, label: str = "") -> None:
        raise NotImplementedError

    def delete(self, account: str) -> None:
        raise NotImplementedError


Runner = Callable[..., Any]  # subprocess.run's signature, injectable for tests


def _run(args: List[str], input_text: Optional[str] = None, timeout: float = 60.0) -> Tuple[int, str, str]:
    proc = subprocess.run(args, input=input_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


# ----------------------------------------------------------------------
# macOS Keychain
# ----------------------------------------------------------------------

class MacKeychain(Backend):
    """``security`` stores generic passwords in the login keychain. The key is written through
    ``security -i`` on standard input, so it never appears in the process list."""

    name = "keychain"
    label = "macOS Keychain"
    TOOL = "/usr/bin/security"
    NOT_FOUND = 44  # errSecItemNotFound as security's exit status

    def __init__(self, run: Runner = _run) -> None:
        self.run = run

    @classmethod
    def available(cls) -> bool:
        return sys.platform == "darwin" and os.path.exists(cls.TOOL)

    def get(self, account: str) -> Optional[str]:
        code, out, err = self.run([self.TOOL, "find-generic-password", "-s", self.service, "-a", account, "-w"])
        if code == 0:
            return out.rstrip("\n")
        if code == self.NOT_FOUND:
            return None
        raise KeystoreError("security find-generic-password failed (%s): %s" % (code, err.strip()))

    def set(self, account: str, secret: str, label: str = "") -> None:
        if any(c in secret for c in '"\\') or any(ord(c) < 33 or ord(c) == 127 for c in secret):
            raise KeystoreError("the key contains characters the Keychain tool cannot take safely")
        label = "".join(c for c in (label or self.service) if c not in '"\\' and ord(c) >= 32)
        command = 'add-generic-password -U -s "%s" -a "%s" -l "%s" -w "%s"\n' % (self.service, account, label, secret)
        code, out, err = self.run([self.TOOL, "-i"], input_text=command)
        problem = (err or "").strip()
        if code != 0 or problem:
            raise KeystoreError("security add-generic-password failed (%s): %s" % (code, problem))

    def delete(self, account: str) -> None:
        code, out, err = self.run([self.TOOL, "delete-generic-password", "-s", self.service, "-a", account])
        if code not in (0, self.NOT_FOUND):
            raise KeystoreError("security delete-generic-password failed (%s): %s" % (code, err.strip()))


# ----------------------------------------------------------------------
# Windows Credential Manager
# ----------------------------------------------------------------------

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
        ("TargetName", ctypes.c_wchar_p),
        ("Comment", ctypes.c_wchar_p),
        ("LastWritten", FILETIME),
        ("CredentialBlobSize", ctypes.c_uint32),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", ctypes.c_uint32),
        ("AttributeCount", ctypes.c_uint32),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.c_wchar_p),
        ("UserName", ctypes.c_wchar_p),
    ]


PCREDENTIALW = ctypes.POINTER(CREDENTIALW)


class WindowsCredentials(Backend):
    """Generic credentials named ``openfillet:<account>``; the key is stored as UTF-16 like Windows'
    own generic passwords."""

    name = "wincred"
    label = "Windows Credential Manager"

    def __init__(self, api: Any = None, last_error: Optional[Callable[[], int]] = None) -> None:
        self._api = api
        self._last_error = last_error

    @staticmethod
    def available() -> bool:
        return sys.platform == "win32"

    @property
    def api(self) -> Any:
        if self._api is None:
            api = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
            api.CredWriteW.argtypes = [PCREDENTIALW, ctypes.c_uint32]
            api.CredWriteW.restype = ctypes.c_int
            api.CredReadW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(PCREDENTIALW)]
            api.CredReadW.restype = ctypes.c_int
            api.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
            api.CredDeleteW.restype = ctypes.c_int
            api.CredFree.argtypes = [ctypes.c_void_p]
            api.CredFree.restype = None
            self._api = api
        return self._api

    def _error(self) -> int:
        if self._last_error is not None:
            return self._last_error()
        return ctypes.get_last_error()  # type: ignore[attr-defined]

    def target(self, account: str) -> str:
        return "%s:%s" % (self.service, account)

    def get(self, account: str) -> Optional[str]:
        pcred = PCREDENTIALW()
        if not self.api.CredReadW(self.target(account), CRED_TYPE_GENERIC, 0, ctypes.pointer(pcred)):
            code = self._error()
            if code == ERROR_NOT_FOUND:
                return None
            raise KeystoreError("CredReadW failed (Windows error %s)" % code)
        try:
            cred = pcred.contents
            blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
            return blob.decode("utf-16-le")
        finally:
            self.api.CredFree(pcred)

    def set(self, account: str, secret: str, label: str = "") -> None:
        data = secret.encode("utf-16-le")
        blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        cred = CREDENTIALW()
        cred.Type = CRED_TYPE_GENERIC
        cred.TargetName = self.target(account)
        cred.Comment = label or "OpenFillet API key"
        cred.CredentialBlobSize = len(data)
        cred.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = account
        if not self.api.CredWriteW(ctypes.pointer(cred), 0):
            raise KeystoreError("CredWriteW failed (Windows error %s)" % self._error())

    def delete(self, account: str) -> None:
        if not self.api.CredDeleteW(self.target(account), CRED_TYPE_GENERIC, 0):
            code = self._error()
            if code != ERROR_NOT_FOUND:
                raise KeystoreError("CredDeleteW failed (Windows error %s)" % code)


# ----------------------------------------------------------------------
# Secret Service (Linux)
# ----------------------------------------------------------------------

class SecretService(Backend):
    """libsecret's ``secret-tool``: the key goes in on standard input, never on the command line."""

    name = "secret-service"
    label = "Secret Service keyring"

    def __init__(self, tool: str = "secret-tool", run: Runner = _run) -> None:
        self.tool = tool
        self.run = run

    @staticmethod
    def find() -> Optional[str]:
        return shutil.which("secret-tool")

    def _attrs(self, account: str) -> List[str]:
        return ["service", self.service, "account", account]

    def probe(self) -> bool:
        """True when a keyring answers (a lookup of a key that does not exist fails without a message)."""
        try:
            code, out, err = self.run([self.tool, "lookup"] + self._attrs("probe-" + uuid.uuid4().hex[:8]), timeout=20)
        except (OSError, subprocess.SubprocessError):
            return False
        return code == 0 or not (err or "").strip()

    def get(self, account: str) -> Optional[str]:
        code, out, err = self.run([self.tool, "lookup"] + self._attrs(account))
        if code == 0:
            return out
        if not (err or "").strip():
            return None  # not found
        raise KeystoreError("secret-tool lookup failed: %s" % err.strip())

    def set(self, account: str, secret: str, label: str = "") -> None:
        code, out, err = self.run([self.tool, "store", "--label=%s" % (label or "OpenFillet API key")]
                                  + self._attrs(account), input_text=secret)
        if code != 0:
            raise KeystoreError("secret-tool store failed: %s" % ((err or "").strip() or "exit status %s" % code))

    def delete(self, account: str) -> None:
        code, out, err = self.run([self.tool, "clear"] + self._attrs(account))
        if code != 0 and (err or "").strip():
            raise KeystoreError("secret-tool clear failed: %s" % err.strip())


# ----------------------------------------------------------------------
# choosing the backend
# ----------------------------------------------------------------------

_UNSET = object()
_backend: Any = _UNSET
_lock = threading.Lock()
_cache: Dict[Tuple[str, str], str] = {}  # (account, revision) -> key
_refused: Dict[Tuple[str, str], str] = {}  # (account, key) -> why the store refused it; not retried in this process


def detect() -> Optional[Backend]:
    """The system's secure store, or None."""
    if os.environ.get(ENV, "").strip().lower() in ("off", "file", "none", "0", "no"):
        return None
    if MacKeychain.available():
        return MacKeychain()
    if WindowsCredentials.available():
        return WindowsCredentials()
    tool = SecretService.find()
    if tool:
        backend = SecretService(tool)
        if backend.probe():
            return backend
    return None


def backend() -> Optional[Backend]:
    global _backend
    with _lock:
        if _backend is _UNSET:
            try:
                _backend = detect()
            except Exception:  # pragma: no cover - never let key storage break the settings
                _backend = None
        return _backend


def set_backend(value: Optional[Backend]) -> Any:
    """Use ``value`` (None: the settings file) in this process; returns the previous choice. Tests."""
    global _backend
    with _lock:
        previous, _backend = _backend, value
        _cache.clear()
        _refused.clear()
    return previous


def reset() -> None:
    """Detect the backend again on next use."""
    set_backend(_UNSET)  # type: ignore[arg-type]


def status() -> Dict[str, Any]:
    """Where new keys go, for Settings."""
    b = backend()
    if b is not None:
        return {"backend": b.name, "label": b.label, "secure": True,
                "note": "API keys are kept in the %s, not in the settings file." % b.label}
    hint = LINUX_HINT if sys.platform.startswith("linux") else ""
    off = os.environ.get(ENV, "").strip().lower() in ("off", "file", "none", "0", "no")
    note = ("%s is set, so API keys are saved in the settings file, readable only by your user account." % ENV
            if off else FILE_NOTE + hint)
    return {"backend": "file", "label": "settings file", "secure": False, "note": note}


def account(profile_id: str, config_file: str) -> str:
    where = hashlib.sha256(os.path.abspath(config_file).encode("utf-8")).hexdigest()[:8]
    return "%s@%s" % (profile_id, where)


# ----------------------------------------------------------------------
# used by config.load_settings / save_settings
# ----------------------------------------------------------------------

def _refs(data: Dict[str, Any]) -> Dict[str, str]:
    ks = data.get("key_store") if isinstance(data, dict) else None
    refs = ks.get("profiles") if isinstance(ks, dict) else None
    return {str(k): str(v) for k, v in (refs or {}).items()} if isinstance(refs, dict) else {}


def fill_keys(profiles: List[Any], data: Dict[str, Any], config_file: str) -> List[str]:
    """Put the stored keys into ``profiles`` (as loaded from ``data``). Returns problems, if any."""
    refs = _refs(data)
    problems: List[str] = []
    if not refs:
        return problems
    b = backend()
    for p in profiles:
        rev = refs.get(p.id)
        if not rev or p.api_key:
            continue
        acct = account(p.id, config_file)
        with _lock:
            cached = _cache.get((acct, rev))
        if cached is not None:
            p.api_key = cached
            continue
        if b is None:
            problems.append("%s: the key is in secure storage, which is not available now" % p.name)
            continue
        try:
            key = b.get(acct)
            if key is None:
                key = b.former().get(acct)
        except (KeystoreError, OSError, subprocess.SubprocessError) as exc:
            problems.append("%s: %s" % (p.name, exc))
            continue
        if key is None:
            problems.append("%s: the saved key was not found in the %s" % (p.name, b.label))
            continue
        with _lock:
            _cache[(acct, rev)] = key
        p.api_key = key
    return problems


def store_keys(data: Dict[str, Any], old: Dict[str, Any], config_file: str) -> List[str]:
    """Move the keys in ``data["profiles"]`` (the settings about to be written) into the store, replace
    them with references and delete keys the new settings no longer have. ``old``: the file as it is.
    Keys the store cannot take stay in ``data`` (the owner-only file). Returns problems, if any."""
    old_refs = _refs(old)
    refs: Dict[str, str] = {}
    problems: List[str] = []
    b = backend()
    for prof in data.get("profiles", []):
        pid, key = str(prof.get("id", "")), prof.get("api_key") or ""
        if not pid or not key:
            continue
        if b is None:
            continue  # the settings file is the fallback
        acct = account(pid, config_file)
        rev = old_refs.get(pid, "")
        with _lock:
            unchanged = bool(rev) and _cache.get((acct, rev)) == key
        if not unchanged:
            rev = uuid.uuid4().hex[:8]
            with _lock:
                refused = _refused.get((acct, key))
            try:
                if refused is not None:
                    raise KeystoreError(refused)
                b.set(acct, key, "OpenFillet: %s" % (prof.get("name") or pid))
            except (KeystoreError, OSError, subprocess.SubprocessError) as exc:
                with _lock:
                    _refused[(acct, key)] = str(exc)
                problems.append("%s: could not save the key in the %s (%s); it stays in the settings file"
                                % (prof.get("name") or pid, b.label, exc))
                continue
            with _lock:
                _cache[(acct, rev)] = key
            if pid in old_refs:  # the key it replaces may be one saved under the former name
                try:
                    b.former().delete(acct)
                except (KeystoreError, OSError, subprocess.SubprocessError) as exc:
                    problems.append("could not delete an old key from the %s: %s" % (b.label, exc))
        prof["api_key"] = ""
        refs[pid] = rev
    for pid in old_refs:
        if pid in refs or b is None:
            continue
        try:
            b.delete(account(pid, config_file))
            b.former().delete(account(pid, config_file))
        except (KeystoreError, OSError, subprocess.SubprocessError) as exc:
            problems.append("could not delete an old key from the %s: %s" % (b.label, exc))
        with _lock:
            for k in [k for k in _cache if k[0] == account(pid, config_file)]:
                _cache.pop(k, None)
    if b is None and old_refs:
        refs = {pid: rev for pid, rev in old_refs.items()
                if any(str(p.get("id")) == pid and not p.get("api_key") for p in data.get("profiles", []))}
    if refs:
        data["key_store"] = {"backend": b.name if b is not None else old.get("key_store", {}).get("backend", ""),
                             "profiles": refs}
    else:
        data.pop("key_store", None)
    return problems


def has_plaintext_keys(data: Dict[str, Any]) -> bool:
    return any(isinstance(p, dict) and p.get("api_key") for p in data.get("profiles", []) or [])
