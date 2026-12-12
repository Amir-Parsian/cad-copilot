"""The add-on's consent question: asked inside FreeCAD before anything goes to a remote model service.

See ``llm/consent.py`` for what counts as remote and where the answer is kept. Every provider checks
the consent again before each request, so code that forgets to ask here still sends nothing.
"""

from __future__ import annotations

from typing import Any, Optional

from ..llm import consent
from .qt import QtWidgets, exec_dialog


class ConsentDialog(QtWidgets.QDialog):
    """Names the service and every kind of data it would receive; Allow or Don't send."""

    def __init__(self, info: dict, parent=None) -> None:
        super().__init__(parent)
        who = "%s (%s)" % (info["label"], info["host"]) if info.get("label") else info["host"]
        self.setWindowTitle("CAD Copilot - send data to %s?" % info["host"])
        self.resize(600, 460)
        lay = QtWidgets.QVBoxLayout(self)
        head = QtWidgets.QLabel("<b>Send data to %s?</b>" % _escape(who))
        lay.addWidget(head)
        intro = QtWidgets.QLabel("CAD Copilot is about to send data to <b>%s</b> (%s), a model service outside this "
                                 "computer. Nothing is sent there until you allow it. It would receive:"
                                 % (_escape(who), _escape(info["service"])))
        intro.setWordWrap(True)
        lay.addWidget(intro)
        items = QtWidgets.QLabel("<ul>%s</ul>" % "".join("<li>%s</li>" % _escape(d) for d in info["data"]))
        items.setWordWrap(True)
        lay.addWidget(items)
        rest = QtWidgets.QLabel("%s The service's own terms and privacy policy apply to what it receives. You can "
                                "withdraw this permission in Settings (Privacy). If what CAD Copilot sends ever "
                                "changes, it asks again." % _escape(info["not_sent"]))
        rest.setWordWrap(True)
        lay.addWidget(rest)
        lay.addStretch(1)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        deny = QtWidgets.QPushButton("Don't send")
        allow = QtWidgets.QPushButton("Allow %s" % info["host"])
        deny.setDefault(True)
        deny.clicked.connect(self.reject)
        allow.clicked.connect(self.accept)
        row.addWidget(deny)
        row.addWidget(allow)
        lay.addLayout(row)


def _escape(text: str) -> str:
    import html

    return html.escape(str(text))


def ensure_consent(parent: Any, profile: Optional[Any]) -> bool:
    """True when ``profile``'s service is local or allowed; otherwise asks, and records a yes."""
    if profile is None or not consent.profile_needs_consent(profile):
        return True
    info = consent.profile_question(profile)
    if not exec_dialog(ConsentDialog(info, parent)):
        return False
    consent.store().grant(info["url"], info.get("label", ""))
    return True


def declined_text(profile: Any) -> str:
    return ("Nothing was sent: you did not allow %s. Choose a local model or allow the service."
            % consent.host_of(consent.profile_service(profile)))
