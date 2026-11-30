"""Thread bridges between the agent worker thread and FreeCAD's GUI thread."""

from __future__ import annotations

import threading
from typing import Any, Callable

from .qt import QtCore, Signal


class _Job:
    __slots__ = ("fn", "args", "kwargs", "done", "result", "exc")

    def __init__(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> None:
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.done = threading.Event()
        self.result: Any = None
        self.exc: Any = None

    def run(self) -> None:
        try:
            self.result = self.fn(*self.args, **self.kwargs)
        except BaseException as exc:  # re-raised in the calling thread
            self.exc = exc
        finally:
            self.done.set()


class MainThreadExecutor(QtCore.QObject):
    """Runs callables on the Qt main thread and blocks the caller until done.

    Must be constructed on the main thread. Calls made from the main thread
    run immediately.
    """

    _submit = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._main = threading.current_thread()
        self._submit.connect(self._run, QtCore.Qt.QueuedConnection)

    def _run(self, job: _Job) -> None:
        job.run()

    def call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if threading.current_thread() is self._main:
            return fn(*args, **kwargs)
        job = _Job(fn, args, kwargs)
        self._submit.emit(job)
        job.done.wait()
        if job.exc is not None:
            raise job.exc
        return job.result


class EventBridge(QtCore.QObject):
    """Delivers agent events from the worker thread to slots on the GUI thread."""

    event = Signal(object)

    def connect_to(self, slot: Callable[[Any], None]) -> None:
        self.event.connect(slot, QtCore.Qt.QueuedConnection)
