"""The FreeCAD chat panel's attachments: attach button, paste, drop, scaling and sending (Qt offscreen)."""

import base64
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui  # noqa: E402

from cad_copilot.agent import Agent  # noqa: E402
from cad_copilot.llm import ChatResponse, Message, ProviderConfig  # noqa: E402
from cad_copilot.llm import attachments as att  # noqa: E402
from cad_copilot.llm.base import Provider  # noqa: E402
from cad_copilot.llm.types import STOP_END, DocumentBlock, ImageBlock, TextBlock  # noqa: E402
from cad_copilot.tools import ToolContext, ToolRegistry  # noqa: E402

PDF = b"%PDF-1.7\n1 0 obj << /Type /Pages /Count 1 >> endobj\n2 0 obj << /Type /Page >> endobj\n%%EOF\n"


class Recording(Provider):
    kind = "fake"

    def __init__(self, **options):
        super().__init__(ProviderConfig(kind="fake", model="fake-vision", options=options))
        self.requests = []

    def generate(self, request, on_event=None, cancel=None):
        self.requests.append(request.messages)
        return ChatResponse(Message("assistant", [TextBlock("seen")]), STOP_END)


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def panel(app, tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_COPILOT_CONFIG", str(tmp_path / "config.json"))
    from cad_copilot.gui.panel import CopilotPanel

    p = CopilotPanel()
    yield p
    p.deleteLater()


def test_large_images_are_scaled_and_other_formats_converted(app, tmp_path):
    from cad_copilot.gui.attach import block_from_file, block_from_image

    big = QtGui.QImage(5000, 2500, QtGui.QImage.Format_ARGB32)
    big.fill(QtGui.QColor(30, 60, 90, 128))
    block = block_from_image(big, "photo.png")
    info = att.inspect(base64.b64decode(block.data))
    assert (info.width, info.height) == (att.TARGET_IMAGE_SIDE, att.TARGET_IMAGE_SIDE // 2)
    # photos become JPEG, on white where they were transparent
    block = block_from_image(big, "photo.png", photo=True)
    assert block.media_type == "image/jpeg"

    bmp = str(tmp_path / "scan.bmp")
    assert QtGui.QImage(120, 80, QtGui.QImage.Format_RGB32).save(bmp)
    block = block_from_file(bmp)
    assert isinstance(block, ImageBlock) and block.media_type == "image/png"
    pdf = tmp_path / "plate.pdf"
    pdf.write_bytes(PDF)
    block = block_from_file(str(pdf))
    assert isinstance(block, DocumentBlock) and block.name == "plate.pdf" and block.pages == 1
    (tmp_path / "notes.txt").write_text("hello")
    with pytest.raises(att.AttachmentError, match="not an image or PDF"):
        block_from_file(str(tmp_path / "notes.txt"))


def test_paste_drop_remove_and_send(panel, tmp_path):
    # paste an image into the message box
    mime = QtCore.QMimeData()
    mime.setImageData(QtGui.QImage(300, 200, QtGui.QImage.Format_RGB32))
    assert panel.input.canInsertFromMimeData(mime)
    panel.input.insertFromMimeData(mime)
    assert [type(b).__name__ for b in panel.attachments] == ["ImageBlock"]
    # pasted text stays text
    text = QtCore.QMimeData()
    text.setText("60 x 40 mm")
    panel.input.insertFromMimeData(text)
    assert panel.input.toPlainText() == "60 x 40 mm" and len(panel.attachments) == 1

    # drop files on it
    png, pdf = tmp_path / "sketch.png", tmp_path / "plate.pdf"
    assert QtGui.QImage(64, 48, QtGui.QImage.Format_RGB32).save(str(png))
    pdf.write_bytes(PDF)
    drop = QtCore.QMimeData()
    drop.setUrls([QtCore.QUrl.fromLocalFile(str(png)), QtCore.QUrl.fromLocalFile(str(pdf))])
    panel.input.insertFromMimeData(drop)
    assert [type(b).__name__ for b in panel.attachments] == ["ImageBlock", "ImageBlock", "DocumentBlock"]
    assert not panel.attach_bar.isHidden() and panel.attach_layout.count() == 4  # three chips and a stretch
    panel.attach_layout.itemAt(1).widget().click()  # remove the sketch
    assert [type(b).__name__ for b in panel.attachments] == ["ImageBlock", "DocumentBlock"]

    # a model that reads no PDFs: the user is told, and nothing is lost
    provider = Recording()
    panel.agent = Agent(provider, ToolRegistry(), ToolContext(), "s")
    panel.send()
    assert panel.entries[-1]["kind"] == "error" and "cannot read PDF files" in panel.entries[-1]["text"]
    assert len(panel.attachments) == 2 and not provider.requests

    provider.config.options["pdf"] = True
    panel.send()
    panel.worker.join(10)
    blocks = provider.requests[0][0].content
    assert [type(b).__name__ for b in blocks] == ["ImageBlock", "DocumentBlock", "TextBlock"]
    assert blocks[2].text == "60 x 40 mm"
    user = next(e for e in panel.entries if e["kind"] == "user")
    assert len(user["images"]) == 1 and user["files"] == ["plate.pdf (PDF, 1 page)"]
    # the transcript finds the thumbnail again (QUrl must not turn its key into a host name)
    image = panel.view.loadResource(int(QtGui.QTextDocument.ImageResource.value), QtCore.QUrl(user["images"][0]))
    assert isinstance(image, QtGui.QImage) and not image.isNull()
    assert panel.attachments == [] and panel.attach_bar.isHidden()
    panel._render()
    assert "plate.pdf" in panel.view.toHtml()
