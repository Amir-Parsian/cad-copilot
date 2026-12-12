"""Demos that work without an API key: a recorded conversation replayed through the real copilot.

A demo is a cassette (:mod:`cad_copilot.bench.cassette`) of the model's side of a conversation, plus
what the page needs to offer it. Playing it runs the real agent loop with the real CAD tools on the
real FreeCAD engine: the geometry is really built, only the model's replies come from the recording.
The provider is the recording's own adapter (OpenAI-compatible Chat Completions, say) with
:class:`PacedReplay` in place of its HTTP client, so nothing is sent anywhere and no key is needed.

A demo file (``resources/demos/<id>.json``)::

    {"format": 1, "demo": "enclosure", "title": "Electronics enclosure", "summary": "...",
     "project": "Demo: electronics enclosure", "prompts": ["Make ...", "Now make a drawing ..."],
     "samples": ["l-bracket.step"], "label": "scripted", "source": "how it was made",
     "profile": {...}, "interactions": [...]}

``prompts`` are the user's messages, one per turn. ``samples`` are files from ``resources/samples``
added to the project (and its model) before the first turn. ``label`` says where the replies came
from: ``scripted`` (a script that stands in for a model, ``tests/demo_scripts.py``; it is not a model)
or ``recorded`` (a real model's replies, recorded with ``cad-copilot bench --record``; the
``profile`` names the model). The page shows which.

Replay is sequential: each request must be the next one in the recording, with the same number of
messages, so a demo always plays in a new project.
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .. import RESOURCES_DIR
from ..bench.cassette import Cassette, CassetteError, ReplayHttp
from ..llm.http import CancelToken

DEMOS_DIR = os.path.join(RESOURCES_DIR, "demos")
SAMPLES_DIR = os.path.join(RESOURCES_DIR, "samples")
LABELS = ("scripted", "recorded")


class Demo:
    """One demo file, checked when it is loaded."""

    def __init__(self, path: str, cassette: Cassette) -> None:
        meta = cassette.meta
        self.path = path
        self.cassette = cassette
        self.id = str(meta.get("demo") or os.path.splitext(os.path.basename(path))[0])
        self.title = str(meta.get("title") or self.id)
        self.summary = str(meta.get("summary") or "")
        self.project = str(meta.get("project") or "Demo: %s" % self.title)
        self.prompts: List[str] = [str(p) for p in meta.get("prompts") or [] if str(p).strip()]
        self.samples: List[str] = [str(s) for s in meta.get("samples") or []]
        self.label = str(meta.get("label") or "scripted")
        self.source = str(meta.get("source") or "")
        self.profile: Dict[str, Any] = dict(meta.get("profile") or {})
        if not self.prompts:
            raise CassetteError("demo %s has no prompts" % path)
        if self.label not in LABELS:
            raise CassetteError("demo %s: label must be one of %s" % (path, ", ".join(LABELS)))
        if not self.profile.get("kind"):
            raise CassetteError("demo %s does not name the provider it was recorded with" % path)
        for name in self.samples:
            if os.path.basename(name) != name or not os.path.isfile(os.path.join(SAMPLES_DIR, name)):
                raise CassetteError("demo %s: no sample file %r" % (path, name))

    @property
    def model(self) -> str:
        """What answered: the recorded model's name, or 'scripted' for a script."""
        return str(self.profile.get("model") or "") if self.label == "recorded" else "scripted"

    def public(self) -> Dict[str, Any]:
        return {"id": self.id, "title": self.title, "summary": self.summary, "project": self.project,
                "prompts": list(self.prompts), "samples": list(self.samples), "label": self.label,
                "model": self.model, "requests": len(self.cassette.interactions)}


def load_demo(path: str) -> Demo:
    return Demo(path, Cassette.load(path))


def list_demos(folder: Optional[str] = None) -> List[Demo]:
    """The demos in ``folder`` (default: the ones that ship with CAD Copilot), sorted by file name.
    Files that cannot be read are left out."""
    folder = folder or DEMOS_DIR
    out = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    for name in names:
        if name.endswith(".json"):
            try:
                out.append(load_demo(os.path.join(folder, name)))
            except CassetteError:
                continue
    out.sort(key=lambda d: (d.cassette.meta.get("order", 99), d.id))
    return out


def find_demo(demo_id: str, folder: Optional[str] = None) -> Optional[Demo]:
    for demo in list_demos(folder):
        if demo.id == demo_id:
            return demo
    return None


def sample_path(name: str) -> str:
    """A sample file that ships with CAD Copilot (ValueError for anything else)."""
    if not name or os.path.basename(name) != name or name.startswith("."):
        raise ValueError("not a sample file: %r" % name)
    path = os.path.join(SAMPLES_DIR, name)
    if not os.path.isfile(path):
        raise ValueError("no sample file %r" % name)
    return path


class PacedReplay(ReplayHttp):
    """Replays the recording at a pace a person can follow: a short pause before each reply, as if the
    model were thinking, and the reply's text streamed in small steps. ``pace`` scales both (0: at once).
    Stopping the turn ends the pause at once."""

    THINK = 0.6  # seconds before each reply
    CHUNK = 0.03  # seconds per streamed event

    def __init__(self, cassette: Cassette, pace: float = 1.0) -> None:
        super().__init__(cassette)
        self.pace = max(0.0, float(pace))

    def _sleep(self, seconds: float, cancel: Optional[CancelToken]) -> None:
        if seconds <= 0:
            return
        if cancel is not None:
            if cancel.wait(seconds):
                cancel.raise_if_cancelled()
        else:
            time.sleep(seconds)

    def stream_sse(self, url: str, headers: Dict[str, str], body: Dict[str, Any],
                   cancel: Optional[CancelToken] = None) -> Iterator[Tuple[Optional[str], str]]:
        self._sleep(self.THINK * self.pace, cancel)
        for item in super().stream_sse(url, headers, body, cancel):
            self._sleep(self.CHUNK * self.pace, cancel)
            yield item

    def post_json(self, url: str, headers: Dict[str, str], body: Dict[str, Any], cancel: Optional[CancelToken] = None) -> Any:
        self._sleep(self.THINK * self.pace, cancel)
        return super().post_json(url, headers, body, cancel)


def demo_provider(demo: Demo, pace: float = 1.0) -> Any:
    """The provider that plays ``demo``: the recording's adapter, replaying instead of sending."""
    from ..config import Profile
    from ..llm import create_provider

    data = {k: v for k, v in demo.profile.items() if k in Profile.__dataclass_fields__}
    data.setdefault("id", "demo")
    data.setdefault("name", "Demo")
    data.setdefault("model", "")
    profile = Profile(**data)
    profile.api_key = "demo"  # adapters refuse to start without a key; nothing is sent anywhere
    config = profile.to_provider_config()
    config.max_retries = 0
    return create_provider(config, PacedReplay(demo.cassette, pace))

