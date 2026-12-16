"""Images and PDF drawings attached to a message in the chat panel (Qt side).

Qt can decode and scale any image, so large photos and formats the models do not take (BMP, TIFF, ...)
are scaled to ``TARGET_IMAGE_SIDE`` and re-encoded as PNG or JPEG here before ``llm.attachments`` checks
them like any attachment.
"""

from __future__ import annotations

import os
from typing import Any

from ..llm import attachments as att
from .qt import QtCore, QtGui

FILE_FILTER = "Images and PDF drawings (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.tif *.tiff *.pdf);;All files (*)"


def _write_only() -> Any:
    flag = getattr(QtCore.QIODevice, "WriteOnly", None)
    return flag if flag is not None else QtCore.QIODevice.OpenModeFlag.WriteOnly


def _encode(img: Any, fmt: str, quality: int = -1) -> bytes:
    data = QtCore.QByteArray()
    buf = QtCore.QBuffer(data)
    buf.open(_write_only())
    img.save(buf, fmt, quality)
    buf.close()
    return bytes(data.data())


def _smooth() -> Any:
    return getattr(QtCore.Qt, "SmoothTransformation", None) or QtCore.Qt.TransformationMode.SmoothTransformation


def _keep_aspect() -> Any:
    return getattr(QtCore.Qt, "KeepAspectRatio", None) or QtCore.Qt.AspectRatioMode.KeepAspectRatio


def _flatten(img: Any) -> Any:
    """The image on white (JPEG has no transparency)."""
    if not img.hasAlphaChannel():
        return img
    fmt = getattr(QtGui.QImage, "Format_RGB32", None) or QtGui.QImage.Format.Format_RGB32
    out = QtGui.QImage(img.size(), fmt)
    out.fill(QtGui.QColor(255, 255, 255))
    painter = QtGui.QPainter(out)
    painter.drawImage(0, 0, img)
    painter.end()
    return out


def block_from_image(img: Any, name: str = "pasted-image.png", photo: bool = False) -> Any:
    """A ``QImage`` as an ``ImageBlock``: scaled to the target size, PNG when that is small enough
    (drawings and screenshots stay sharp), JPEG otherwise or for ``photo``."""
    if img is None or img.isNull():
        raise att.AttachmentError("%s could not be read as an image." % name)
    side = min(att.TARGET_IMAGE_SIDE, max(img.width(), img.height()))
    stem = os.path.splitext(name)[0] or "image"
    for _ in range(6):
        scaled = img
        if max(img.width(), img.height()) > side:
            scaled = img.scaled(side, side, _keep_aspect(), _smooth())
        if not photo:
            data = _encode(scaled, "PNG")
            if len(data) <= att.MAX_IMAGE_BYTES:
                return att.make_block(data, stem + ".png")
        data = _encode(_flatten(scaled), "JPG", 90)
        if data and len(data) <= att.MAX_IMAGE_BYTES:
            return att.make_block(data, stem + ".jpg")
        side = int(side * 0.75)
    raise att.AttachmentError("%s could not be made small enough to send." % name)


def block_from_file(path: str) -> Any:
    """An image or PDF file as a message block; images are scaled down when they are too large."""
    name = os.path.basename(path)
    with open(path, "rb") as fh:
        kind = att.sniff(fh.read(1024))
    if kind == att.PDF_TYPE:
        return att.load_file(path)
    if kind in att.IMAGE_TYPES:
        try:
            if os.path.getsize(path) <= att.MAX_IMAGE_BYTES:
                with open(path, "rb") as fh:
                    data = fh.read()
                info = att.inspect(data, name)
                if max(info.width, info.height) <= att.TARGET_IMAGE_SIDE:
                    return att.make_block(data, name)
        except att.AttachmentError:
            pass  # too large: scale it below
    img = QtGui.QImage(path)
    if img.isNull():
        raise att.AttachmentError("%s is not an image or PDF this panel can read. Attach PNG, JPEG, WebP or GIF "
                                  "images or PDF documents." % name)
    return block_from_image(img, name, photo=kind == "image/jpeg")
