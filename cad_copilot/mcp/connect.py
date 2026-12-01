"""Reach the MCP server of a running FreeCAD GUI: the connection file and the stdio relay.

When the user starts the MCP server in FreeCAD (CAD Copilot > MCP server), FreeCAD writes a
connection file, ``<FreeCAD user data>/cad_copilot/mcp.json``, readable by the user only::

    {"url": "http://127.0.0.1:8766/mcp", "token": "...", "pid": 1234, "version": "0.1.0"}

The token stays the same across restarts, so client configurations keep working.

``cad-copilot mcp --connect`` is a stdio server for clients that only launch stdio servers (Claude
Desktop, for example): it reads JSON-RPC messages from stdin, posts each one to that URL with the
token, and writes the replies to stdout. It needs neither FreeCAD nor anything outside the
standard library, so any Python 3.8+ can run it.
"""

from __future__ import annotations

import glob
import http.client
import json
import os
import secrets
import sys
import time
import urllib.parse
from typing import Any, Callable, Dict, List, Optional

from .. import PACKAGE_DIR, __version__
from .http import NAMED_METHODS, encode_header_value
from .server import INTERNAL_ERROR, META_VERSION, PARSE_ERROR, dumps, error_response

CONNECTION_ENV = "CAD_COPILOT_MCP_CONNECTION"
CONNECTION_NAME = "mcp.json"
DEFAULT_PORT = 8766


class RelayError(Exception):
    """FreeCAD's MCP server cannot be reached; the message tells the user what to do."""


# ----------------------------------------------------------------------
# the connection file
# ----------------------------------------------------------------------

def connection_path() -> str:
    """Where FreeCAD writes the connection file (``$CAD_COPILOT_MCP_CONNECTION`` overrides it)."""
    env = os.environ.get(CONNECTION_ENV)
    if env:
        return os.path.abspath(os.path.expanduser(env))
    try:
        import FreeCAD  # type: ignore

        return os.path.join(FreeCAD.getUserAppDataDir(), "cad_copilot", CONNECTION_NAME)
    except Exception:
        from ..config import config_path

        return os.path.join(os.path.dirname(config_path()), CONNECTION_NAME)


def read_connection(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError:
        raise RelayError("no connection file at %s. In FreeCAD, open CAD Copilot > MCP server and click Start." % path)
    except ValueError:
        raise RelayError("the connection file %s is damaged; start the MCP server in FreeCAD again." % path)
    if not isinstance(data, dict) or not data.get("url") or not data.get("token"):
        raise RelayError("the connection file %s is incomplete; start the MCP server in FreeCAD again." % path)
    return data


def stored_token(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            token = json.load(fh).get("token")
    except (OSError, ValueError, AttributeError):
        return None
    return token if isinstance(token, str) and len(token) >= 32 else None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def write_connection(path: str, url: str, token: str) -> str:
    """Write the connection file with owner-only permissions (like config.json)."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    data = {"url": url, "token": token, "pid": os.getpid(), "version": __version__, "started": int(time.time())}
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - e.g. Windows
        pass
    return path


def candidate_files() -> List[str]:
    """Connection files in FreeCAD's user data folders (all versions: FreeCAD 1.1+ uses ``v1-1/`` etc.)."""
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        bases = [os.path.join(home, "Library", "Application Support", "FreeCAD"),
                 os.path.join(home, "Library", "Preferences", "FreeCAD")]
    elif os.name == "nt":
        bases = [os.path.join(os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"), "FreeCAD")]
    else:
        data = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
        bases = [os.path.join(data, "FreeCAD"), os.path.join(home, ".FreeCAD"),
                 os.path.join(home, ".var", "app", "org.freecad.FreeCAD", "data", "FreeCAD"),
                 os.path.join(home, "snap", "freecad", "common", ".local", "share", "FreeCAD")]
    found = []
    for base in bases:
        found += glob.glob(os.path.join(glob.escape(base), "cad_copilot", CONNECTION_NAME))
        found += glob.glob(os.path.join(glob.escape(base), "v*", "cad_copilot", CONNECTION_NAME))
    return found


def find_connection_file() -> Optional[str]:
    """``$CAD_COPILOT_MCP_CONNECTION``, else the most recently written connection file."""
    env = os.environ.get(CONNECTION_ENV)
    if env:
        return os.path.abspath(os.path.expanduser(env))
    files = candidate_files()
    return max(files, key=os.path.getmtime) if files else None


def client_setup(url: str, token: str, connection_file: str) -> str:
    """Instructions for connecting clients, shown in FreeCAD's MCP server dialog."""
    addon_dir = os.path.dirname(PACKAGE_DIR)
    python = "python" if os.name == "nt" else "python3"
    args = ["-m", "cad_copilot", "mcp", "--connect", connection_file]
    stdio = (
        '{\n  "mcpServers": {\n    "freecad": {\n      "command": %s,\n      "args": %s,\n'
        '      "env": {"PYTHONPATH": %s}\n    }\n  }\n}'
        % (json.dumps(python), json.dumps(args), json.dumps(addon_dir))
    )
    return (
        "Claude Code:\n"
        '  claude mcp add --transport http freecad %s --header "Authorization: Bearer %s"\n\n'
        "Other clients that connect to HTTP servers (Cursor, VS Code, ...): use the URL\n"
        "  %s\nwith the header\n  Authorization: Bearer %s\n\n"
        "Claude Desktop and other clients that start stdio servers (claude_desktop_config.json;\n"
        "any Python 3.8 or newer can run the relay):\n%s\n"
        % (url, token, url, token, stdio)
    )


# ----------------------------------------------------------------------
# the relay
# ----------------------------------------------------------------------

class Relay:
    """Forwards JSON-RPC messages to FreeCAD's Streamable HTTP endpoint, one at a time."""

    def __init__(self, connection_file: Optional[str] = None, log: Optional[Callable[[str], None]] = None) -> None:
        self.connection_file = connection_file
        self.log = log or _stderr_log
        self.version: Optional[str] = None  # negotiated by a legacy client's initialize

    def forward_line(self, raw: bytes) -> List[Any]:
        """One line from the client in; the messages to write back out."""
        try:
            message = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            return [error_response(None, PARSE_ERROR, "Parse error: %s" % exc)]
        is_dict = isinstance(message, dict)
        method = message.get("method") if is_dict else None
        rid = message.get("id") if is_dict and isinstance(method, str) else None
        try:
            replies = self.post(message)
        except RelayError as exc:
            self.log(str(exc))
            return [error_response(rid, INTERNAL_ERROR, str(exc))] if rid is not None else []
        for reply in replies:
            if isinstance(reply, dict) and rid is not None:
                if "error" in reply and reply.get("id") is None:
                    reply["id"] = rid  # e.g. a 401 or 403 answered before the body was read
                if method == "initialize" and isinstance(reply.get("result"), dict):
                    self.version = reply["result"].get("protocolVersion") or self.version
        return replies

    def post(self, message: Any) -> List[Any]:
        path = self.connection_file or find_connection_file()
        if not path:
            raise RelayError("FreeCAD's MCP server was never started on this computer: in FreeCAD, open "
                             "CAD Copilot > MCP server and click Start.")
        conn = read_connection(path)
        url = urllib.parse.urlsplit(conn["url"])
        if url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost"):
            raise RelayError("refusing to send the token to %s: FreeCAD's MCP server only listens on 127.0.0.1"
                             % conn["url"])
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer %s" % conn["token"],
        }
        headers.update(self._mirror_headers(message))
        try:
            client = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=None)
            try:
                client.request("POST", url.path or "/", dumps(message).encode("utf-8"), headers)
                resp = client.getresponse()
                body = resp.read()
            finally:
                client.close()
        except (OSError, http.client.HTTPException) as exc:
            raise RelayError("FreeCAD's MCP server at %s is not reachable (%s). Is FreeCAD running with the MCP "
                             "server started (CAD Copilot > MCP server)?" % (conn["url"], exc))
        if resp.status == 401:
            raise RelayError("FreeCAD rejected the token from %s; start the MCP server in FreeCAD again." % path)
        if resp.status == 202 or not body.strip():
            return []
        if "text/event-stream" in (resp.getheader("Content-Type") or ""):
            return parse_sse(body.decode("utf-8", "replace"))
        try:
            return [json.loads(body.decode("utf-8"))]
        except (ValueError, UnicodeDecodeError):
            raise RelayError("unexpected reply from FreeCAD's MCP server (HTTP %d)" % resp.status)

    def _mirror_headers(self, message: Any) -> Dict[str, str]:
        """The Streamable HTTP headers that mirror the body (protocol version, method, name)."""
        if not isinstance(message, dict) or not isinstance(message.get("method"), str):
            return {}
        method = message["method"]
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        headers = {}
        if _header_safe(method):
            headers["Mcp-Method"] = method
        version = meta.get(META_VERSION) or (self.version if method != "initialize" else None)
        if isinstance(version, str) and _header_safe(version):
            headers["MCP-Protocol-Version"] = version
        name = params.get(NAMED_METHODS.get(method, ""))
        if isinstance(name, str):
            headers["Mcp-Name"] = encode_header_value(name)
        return headers


def _header_safe(value: str) -> bool:
    """Values the server compares verbatim; anything else is left out (the server then reports the mismatch)."""
    return encode_header_value(value) == value


def _stderr_log(text: str) -> None:
    sys.stderr.write("cad-copilot mcp --connect: %s\n" % text)
    sys.stderr.flush()


def parse_sse(text: str) -> List[Any]:
    """The JSON messages in a Server-Sent Events body."""
    out = []
    for event in text.replace("\r\n", "\n").split("\n\n"):
        data = "\n".join(line[5:].lstrip(" ") for line in event.split("\n") if line.startswith("data:"))
        if data.strip():
            try:
                out.append(json.loads(data))
            except ValueError:
                pass
    return out


def relay(instream: Any, outstream: Any, connection_file: Optional[str] = None) -> int:
    """``cad-copilot mcp --connect``: relay stdio to FreeCAD's MCP server until stdin closes."""
    session = Relay(connection_file)
    target = connection_file or find_connection_file()
    session.log("relaying to FreeCAD's MCP server (connection file: %s)" % (target or "not found yet"))
    try:
        while True:
            raw = instream.readline()
            if not raw:
                return 0
            if not raw.strip():
                continue
            for reply in session.forward_line(raw):
                outstream.write(dumps(reply).encode("utf-8") + b"\n")
                outstream.flush()
    except KeyboardInterrupt:
        return 0
