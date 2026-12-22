"""Non-blocking file availability hints for the home page."""
from pathlib import Path
from queue import SimpleQueue
from threading import Thread

from PySide6.QtCore import QObject, QTimer, Signal, Slot


def _check_file(path, ticket, results):
    # No reference to a QObject or document. A filesystem can remain blocked
    # after the user cancels a request or closes the entire viewer.
    try:
        available = Path(path).is_file()
    except (OSError, ValueError):
        available = False
    results.put((path, ticket, available))


class RecentWorkspaceChecks(QObject):
    # None means we never obtained a filesystem result.
    checked = Signal(str, object)

    def __init__(self, parent):
        super().__init__(parent)
        self._results = SimpleQueue()
        self._pending = {}
        self._running = set()
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._drain)

    def check(self, path, *, fresh=False):
        # Each of the five history rows is independent of the file writer.
        # Repeated cancel/open while one path stalls must not keep creating
        # threads. Queue only the most recent request for that path.
        if path in self._pending and not fresh:
            return
        self._pending[path] = object()
        if path not in self._running:
            self._start(path)
        if not self._timer.isActive():
            self._timer.start()

    def _start(self, path):
        self._running.add(path)
        ticket = self._pending[path]
        try:
            Thread(target=_check_file, args=(path, ticket, self._results),
                   name="recent-workspace", daemon=True).start()
        except (RuntimeError, OSError, MemoryError):
            self._results.put((path, ticket, None))

    def forget(self, path):
        self._pending.pop(path, None)
        if not self._pending:
            self.clear()

    def clear(self):
        self._timer.stop()
        self._pending.clear()

    @Slot()
    def _drain(self):
        while not self._results.empty():
            path, ticket, available = self._results.get_nowait()
            self._running.remove(path)
            if self._pending.get(path) is ticket:
                del self._pending[path]
                self.checked.emit(path, available)
            elif path in self._pending:
                self._start(path)
        if not self._pending:
            self._timer.stop()
