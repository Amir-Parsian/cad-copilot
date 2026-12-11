"""The panel's Properties section: what the web app's Properties panel shows, for FreeCAD's selection.

For a selected face or edge its geometry (type, area or length, radius, centre, normal or axis), for an
object an overview (size, volume, area, centre of mass, material and mass; sketches and meshes their
own) and then its properties in FreeCAD's groups with the expressions that drive them, all from
:func:`cad_copilot.scene.properties.object_properties`. Read-only: FreeCAD's own property editor
changes them. The section is collapsible, and computes nothing while it is collapsed.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from .qt import QtCore, QtGui, QtWidgets
from .ribbon import _active_object, freecad_selection, load_params, save_params

MAX_HEIGHT = 260


def selected_target(items: List[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """The object and element the section shows: the first selected (as the web app's panel shows the
    last thing clicked)."""
    for it in items:
        elements = it.get("elements") or []
        return {"object": it["object"], "element": elements[0] if elements else ""}
    return None


class PropertiesView(QtWidgets.QWidget):
    """A header that folds the section, and a read-only tree of sections and rows."""

    def __init__(self, selection: Optional[Callable[[], List[Dict[str, Any]]]] = None,
                 lookup: Optional[Callable[[str], Any]] = None, parent=None) -> None:
        super().__init__(parent)
        self.selection = selection or freecad_selection
        self.lookup = lookup or _active_object
        self.cache: Dict[str, Any] = {}  # measures of objects whose geometry did not change
        self.data: Optional[Dict[str, Any]] = None
        self.target: Optional[Dict[str, str]] = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)
        self.header = QtWidgets.QToolButton()
        self.header.setObjectName("properties_header")
        self.header.setCheckable(True)
        self.header.setAutoRaise(True)
        self.header.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.header.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.header.setToolTip("Show or hide the properties of what is selected (read-only)")
        self.header.toggled.connect(self._toggled)
        lay.addWidget(self.header)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setObjectName("properties_tree")
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.tree.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.tree.setTextElideMode(QtCore.Qt.ElideRight)
        lay.addWidget(self.tree)
        self.header.setChecked(bool(load_params("PropertiesOpen", False)))
        self._toggled(self.header.isChecked())

    @property
    def expanded(self) -> bool:
        return self.header.isChecked()

    def _toggled(self, on: bool) -> None:
        self.header.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        self.tree.setVisible(on)
        save_params("PropertiesOpen", bool(on))
        self.refresh()

    def _title(self) -> str:
        d = self.data
        if not self.expanded or d is None:
            return "Properties"
        what = d["label"] + (" · %s" % d["element"] if d.get("element") else "")
        return "Properties: %s" % what

    def refresh(self) -> None:
        """Show the properties of the selection as it is now (nothing is computed while folded)."""
        if not self.expanded:
            self.header.setText("Properties")
            return
        try:
            target = selected_target(self.selection())
        except Exception:
            target = None
        self.target = target
        self.data = None
        error = ""
        if target is not None:
            obj = self.lookup(target["object"])
            if obj is None:
                error = "%s is not in the document any more." % target["object"]
            else:
                from ..scene.properties import object_properties

                try:
                    self.data = object_properties(obj, target["element"], cache=self.cache)
                except Exception as exc:  # e.g. an element the object does not have after a recompute
                    error = str(exc)
        self._fill(error)
        self.header.setText(self._title())

    def _fill(self, error: str) -> None:
        tree = self.tree
        tree.clear()
        muted = QtGui.QBrush(self.palette().color(QtGui.QPalette.PlaceholderText)
                             if hasattr(QtGui.QPalette, "PlaceholderText") else QtGui.QColor("#888"))
        d = self.data
        if d is None:
            item = QtWidgets.QTreeWidgetItem([error or "Select an object, a face or an edge.", ""])
            item.setForeground(0, QtGui.QBrush(QtGui.QColor("#c0392b")) if error else muted)
            item.setFirstColumnSpanned(True)
            tree.addTopLevelItem(item)
            item.setFirstColumnSpanned(True)
            self._fit()
            return
        head = QtWidgets.QTreeWidgetItem([d["label"], d["type"]])
        font = head.font(0)
        font.setBold(True)
        head.setFont(0, font)
        head.setToolTip(0, "%s (%s)" % (d["label"], d["object"]))
        head.setForeground(1, muted)
        tree.addTopLevelItem(head)
        if d.get("error"):
            item = QtWidgets.QTreeWidgetItem(["Error", d["error"]])
            item.setForeground(1, QtGui.QBrush(QtGui.QColor("#c0392b")))
            item.setToolTip(1, d["error"])
            tree.addTopLevelItem(item)
        for section in d["sections"]:
            top = QtWidgets.QTreeWidgetItem([section["title"], ""])
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            top.setFirstColumnSpanned(True)
            tree.addTopLevelItem(top)
            top.setFirstColumnSpanned(True)
            for row in section["rows"]:
                value = row.get("value", "")
                child = QtWidgets.QTreeWidgetItem([row["name"], value])
                tip = [value]
                if row.get("detail"):
                    tip.append(row["detail"])
                if row.get("expression"):
                    child.setText(1, "%s  = %s" % (value, row["expression"]))
                    tip.append("Driven by the expression %s" % row["expression"])
                    f2 = child.font(1)
                    f2.setItalic(True)
                    child.setFont(1, f2)
                child.setToolTip(1, "\n".join(t for t in tip if t))
                child.setToolTip(0, row["name"])
                top.addChild(child)
            top.setExpanded(True)
        tree.resizeColumnToContents(0)
        if tree.columnWidth(0) > 170:
            tree.setColumnWidth(0, 170)
        self._fit()

    def _fit(self) -> None:
        """As tall as the rows, up to MAX_HEIGHT (then it scrolls)."""
        tree = self.tree
        rows = 0
        it = QtWidgets.QTreeWidgetItemIterator(tree)
        while it.value() is not None:
            rows += 1
            it += 1
        row = tree.sizeHintForRow(0) if tree.topLevelItemCount() else 18
        tree.setFixedHeight(min(MAX_HEIGHT, max(1, rows) * max(row, 12) + 2 * tree.frameWidth() + 2))
