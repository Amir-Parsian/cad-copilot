"""Launch assets: the README's images exist and stay small, the social preview has GitHub's size, the
changelog's links resolve, and the scripted demo behind the screenshots only makes valid tool calls."""

import json
import os
import re
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMAGES = os.path.join(ROOT, "docs", "images")
MAX_IMAGE_BYTES = 300 * 1024


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def png_size(path):
    with open(path, "rb") as fh:
        head = fh.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n", path
    return struct.unpack(">II", head[16:24])


def test_readme_images_exist_and_are_small():
    readme = read("README.md")
    used = re.findall(r"\]\((docs/images/[^)\s]+)\)", readme)
    assert "docs/images/hero.png" in used[:1], "the hero image comes first"
    assert len(used) >= 6
    for rel in used:
        path = os.path.join(ROOT, rel)
        assert os.path.isfile(path), rel
        assert os.path.getsize(path) <= MAX_IMAGE_BYTES, (rel, os.path.getsize(path))


def test_every_image_is_small():
    for name in os.listdir(IMAGES):
        assert os.path.getsize(os.path.join(IMAGES, name)) <= MAX_IMAGE_BYTES, name


def test_screenshots_are_high_resolution():
    # captured at deviceScaleFactor 2 from a 1440 x 900 window
    assert png_size(os.path.join(IMAGES, "hero.png")) == (2880, 1800)


def test_social_preview_has_githubs_size():
    path = os.path.join(IMAGES, "social-preview.png")
    assert png_size(path) == (1280, 640)
    assert os.path.getsize(path) < 1024 * 1024


def test_changelog_follows_keep_a_changelog():
    text = read("CHANGELOG.md")
    headings = re.findall(r"^## \[([^\]]+)\]", text, re.M)
    assert headings[:2] == ["Unreleased", "0.1.0"], headings
    defined = set(re.findall(r"^\[([^\]]+)\]: https://", text, re.M))
    for ref in set(re.findall(r"\[(#\d+)\]", text)) | set(headings):
        assert ref in defined, ref
    # every merged pull request so far is in 0.1.0
    for n in range(1, 19):
        assert "[#%d]" % n in text, n
    version = re.search(r'^version = "([^"]+)"', read("pyproject.toml"), re.M).group(1)
    assert "## [%s]" % version in text


@pytest.fixture
def demo():
    sys.path.insert(0, os.path.join(ROOT, "tools", "screenshots"))
    try:
        import demo_model
    finally:
        sys.path.pop(0)
    return demo_model


def test_demo_calls_are_valid_tool_calls(demo):
    """Each scripted step, fed plausible results, calls registered tools with arguments that validate."""
    from cad_copilot.llm.types import ToolCall
    from cad_copilot.tools import build_registry

    reg = build_registry()
    result = json.dumps({"created": {"name": "Obj"}, "elements": [{"name": "Edge1"}, {"name": "Face2"}],
                         "total_mass_kg": 0.27867})
    calls = []
    previous = []
    for step in demo.STEPS:
        text, step_calls = step([result] * max(1, len(previous))) if callable(step) else step
        assert isinstance(text, str)
        calls += step_calls
        previous = step_calls
    assert [c[0] for c in calls].count("export_drawing") == 2
    for i, (name, args) in enumerate(calls):
        assert name in reg, name
        reg.prepare(ToolCall("c%d" % i, name, args))  # raises on a schema mismatch
    assert demo.STEPS[-1][0].startswith("Made an A3 drawing")


@pytest.fixture
def showcase():
    sys.path.insert(0, os.path.join(ROOT, "tools", "demo"))
    try:
        import showcase_model
    finally:
        sys.path.pop(0)
    return showcase_model


def test_showcase_calls_are_valid_tool_calls(showcase):
    """The demo film's scripted steps call registered tools with arguments that validate."""
    from cad_copilot.llm.types import ToolCall
    from cad_copilot.tools import build_registry

    reg = build_registry()
    result = json.dumps({"created": {"name": "Obj"}, "elements": [{"name": "Edge1"}, {"name": "Face2"}],
                         "mass_g": 2098.75})
    calls, previous = [], []
    for step in showcase.STEPS:
        text, step_calls = step([result] * max(1, len(previous))) if callable(step) else step
        assert isinstance(text, str)
        calls += step_calls
        previous = step_calls
    names = [c[0] for c in calls]
    assert names.count("set_property") == 6 and "add_section_view" in names, names
    for i, (name, args) in enumerate(calls):
        assert name in reg, name
        reg.prepare(ToolCall("c%d" % i, name, args))  # raises on a schema mismatch
    assert len(showcase.PROMPTS) == 3


def test_demo_film_is_in_the_repository():
    if not os.path.isdir(os.path.join(ROOT, "docs", "demo")):
        pytest.skip("the source distribution leaves the film out (pyproject.toml)")
    film = os.path.join(ROOT, "docs", "demo", "cad-copilot-demo.mp4")
    poster = os.path.join(ROOT, "docs", "demo", "poster.png")
    with open(film, "rb") as fh:
        assert fh.read(12)[4:8] == b"ftyp"  # an MP4
    assert os.path.getsize(film) < 12 * 1024 * 1024, "keep the film small enough for a git repository"
    assert png_size(poster) == (1280, 720)
    assert os.path.getsize(poster) <= MAX_IMAGE_BYTES
    assert "docs/demo/cad-copilot-demo.mp4" in read("README.md")
