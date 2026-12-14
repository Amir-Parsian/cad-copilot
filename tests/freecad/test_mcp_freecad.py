"""MCP server with a real FreeCAD: `python -m cad_copilot mcp` (and freecadcmd) driven over stdio as a subprocess."""

import json
import os
import queue
import shutil
import subprocess
import sys
import threading

import pytest

from cad_copilot.cli import join_command_line

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Client:
    """A minimal MCP client over the stdio transport of a server subprocess."""

    def __init__(self, argv, env, cwd):
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env=env, cwd=cwd)
        self.lines = queue.Queue()
        self.stdout = []
        self.stderr = []
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.stdout, self.lines), daemon=True).start()
        threading.Thread(target=self._pump, args=(self.proc.stderr, self.stderr, None), daemon=True).start()
        self.next_id = 0

    @staticmethod
    def _pump(stream, store, q):
        for line in iter(stream.readline, b""):
            store.append(line.decode("utf-8", "replace"))
            if q is not None:
                q.put(store[-1])

    def request(self, method, params=None, timeout=120):
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError("no reply to %s; stderr:\n%s" % (method, "".join(self.stderr)))
        reply = json.loads(line)  # anything but a JSON-RPC message on stdout fails here
        assert reply["id"] == self.next_id, reply
        return reply

    def send(self, msg):
        self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def call(self, name, **arguments):
        reply = self.request("tools/call", {"name": name, "arguments": arguments})
        assert "result" in reply, reply
        result = reply["result"]
        text = result["content"][0]["text"]
        return result["isError"], text

    def close(self, timeout=60):
        self.proc.stdin.close()
        code = self.proc.wait(timeout=timeout)
        return code


def freecad_env(tmp_path):
    import FreeCAD

    env = dict(os.environ)
    env["FREECAD_LIB"] = os.path.dirname(FreeCAD.__file__)
    env["CAD_COPILOT_CONFIG"] = str(tmp_path / "config.json")
    env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
    return env


def initialize(client):
    reply = client.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                          "clientInfo": {"name": "pytest", "version": "1"}})
    assert reply["result"]["protocolVersion"] == "2025-11-25"
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return reply["result"]


def test_headless_mcp_session(tmp_path):
    from cad_copilot.tools import build_registry

    root = tmp_path / "work"
    root.mkdir()
    saved = tmp_path / "model.FCStd"
    client = Client([sys.executable, "-m", "cad_copilot", "mcp", "--root", str(root), "--save", str(saved)],
                    freecad_env(tmp_path), str(tmp_path))
    try:
        init = initialize(client)
        assert "freecad://context" in init["instructions"] and str(root) in init["instructions"]

        tools = client.request("tools/list")["result"]["tools"]
        expected = [s for s in build_registry().specs(gui_available=False) if s.name != "run_python"]
        assert [t["name"] for t in tools] == [s.name for s in expected]
        assert all(t["inputSchema"] == s.parameters for t, s in zip(tools, expected))

        err, text = client.call("create_primitive", kind="box", length=40, width=30, height=10, label="Plate")
        assert not err, text
        assert json.loads(text)["created"]["volume"] == pytest.approx(12000)
        err, text = client.call("measure", a="Plate")
        assert not err and json.loads(text)["volume"] == pytest.approx(12000), text

        # a fillet larger than the plate leaves an invalid feature: reported and rolled back
        err, text = client.call("fillet", object="Plate", edges=["Edge1"], radius=50)
        assert err and "rolled back" in text, text
        err, text = client.call("get_document_info")
        assert [o["label"] for o in json.loads(text)["objects"]] == ["Plate"]

        err, text = client.call("export_file", path=str(tmp_path / "outside.step"))
        assert err and "only files in the project folder are accessible" in text
        err, text = client.call("manage_document", action="save_as", path=str(tmp_path / "outside.FCStd"))
        assert err and "only files in the project folder are accessible" in text
        err, text = client.call("export_file", path="plate.step")  # STEP export prints to stdout in C++
        assert not err, text
        assert (root / "plate.step").stat().st_size > 0 and not (tmp_path / "outside.step").exists()

        # headless capture_view renders in software and comes back as MCP image content
        shot = client.request("tools/call", {"name": "capture_view", "arguments": {"width": 320, "height": 256}})
        images = [c for c in shot["result"]["content"] if c["type"] == "image"]
        assert not shot["result"]["isError"] and images and images[0]["mimeType"] == "image/png", shot
        assert images[0]["data"].startswith("iVBOR")  # base64 of the PNG signature

        reply = client.request("tools/call", {"name": "run_python", "arguments": {"code": "1"}})
        assert reply["error"]["code"] == -32602 and "--allow-python" in reply["error"]["message"]

        context = client.request("resources/read", {"uri": "freecad://context"})["result"]["contents"][0]["text"]
        assert "Plate" in context and "headless" in context

        modern = client.request("tools/call", {"name": "measure", "arguments": {"a": "Plate"}, "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {}}})
        assert modern["result"]["resultType"] == "complete" and not modern["result"]["isError"]
    finally:
        code = client.close()
    assert code == 0, "".join(client.stderr)
    assert saved.exists()
    for line in client.stdout:
        assert json.loads(line)["jsonrpc"] == "2.0"


@pytest.mark.skipif(shutil.which("freecadcmd") is None, reason="freecadcmd is not on PATH")
def test_freecadcmd_keeps_stdout_clean(tmp_path):
    env = freecad_env(tmp_path)
    env["CAD_COPILOT_ARGS"] = join_command_line(["mcp", "--allow-python", "--root", str(tmp_path)])
    code = "import sys; sys.path.insert(0, %r); import cad_copilot.cli as c; c.main()" % ROOT
    client = Client([shutil.which("freecadcmd"), "-c", code], env, str(tmp_path))
    try:
        initialize(client)
        err, text = client.call("create_primitive", kind="cylinder", radius=5, height=10)
        assert not err, text
        err, text = client.call("run_python", code="print('hello'); App.Console.PrintMessage('console\\n'); 6 * 7")
        assert not err and json.loads(text) == {"output": "hello\n", "result": "42"}, text
        err, text = client.call("export_file", path="part.step")
        assert not err, text
    finally:
        status = client.close()
    assert status == 0, "".join(client.stderr)
    for line in client.stdout:
        assert json.loads(line)["jsonrpc"] == "2.0"
    assert "console" in "".join(client.stderr)
