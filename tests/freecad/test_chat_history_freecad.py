"""Retry and screenshots in the web app with a real FreeCAD: the turn's changes are undone before the
request runs again, and capture_view's pictures are kept as files."""

import os

from cad_copilot.llm.types import ToolCall
from cad_copilot.web.conversation import IMAGE_NAME

from test_web_freecad import BOX_VOLUME, chat, plate_step, upload, volume_of, web  # noqa: F401


def test_retry_undoes_the_turn_and_keeps_screenshots(web, plate_step):  # noqa: F811
    svc, worker, provider, new_service = web
    pid = svc.create_project("Plate")["id"]
    base = upload(svc, pid, plate_step)["imported"]["objects"][0]
    provider.script = [
        [ToolCall("a", "fillet", {"object": base, "radius": 2, "edges": ["Edge1", "Edge3"]})],
        [ToolCall("b", "capture_view", {"view": "iso", "width": 320, "height": 256})],
        "Rounded two edges.",
    ]
    events = chat(svc, worker, pid, "round two edges")
    shot = next(e for e in events if e["kind"] == "tool_end" and e["name"] == "capture_view")
    assert shot["state"] == "ok" and len(shot["images"]) == 1 and IMAGE_NAME.match(shot["images"][0])
    path = svc.image_path(pid, shot["images"][0])
    with open(path, "rb") as fh:
        assert fh.read(8) == b"\x89PNG\r\n\x1a\n"
    once = volume_of(svc.export_model(pid, "brep")[0])
    assert once < BOX_VOLUME - 1

    # Retry: the fillet is undone first, so the second one is not added on top
    provider.script = [
        [ToolCall("c", "fillet", {"object": base, "radius": 2, "edges": ["Edge1", "Edge3"]})],
        "Rounded them again.",
    ]
    turn_id = svc.rerun_turn(pid)["turn"]
    turn = svc.turn(pid, turn_id)
    worker.run(until=lambda: turn.done)
    assert [e["state"] for e in turn.events if e["kind"] == "tool_end"] == ["ok"]
    assert abs(volume_of(svc.export_model(pid, "brep")[0]) - once) < 1e-6
    rows = svc.transcript(pid)
    assert [r["kind"] for r in rows] == ["user", "tool", "assistant"] and rows[-1]["text"] == "Rounded them again."
    # the first conversation, with its screenshot, is kept
    branches = os.listdir(os.path.join(svc.store.project_dir(pid), "branches"))
    assert len(branches) == 1 and os.path.exists(path)

    # the screenshot of a kept turn shows after a restart
    provider.script = [[ToolCall("d", "capture_view", {"view": "top", "width": 256, "height": 256})], "Looks fine."]
    chat(svc, worker, pid, "how does it look from the top?")
    later = new_service()
    tool = [r for r in later.transcript(pid) if r["kind"] == "tool"][-1]
    assert tool["name"] == "capture_view" and os.path.exists(later.image_path(pid, tool["images"][0]))
