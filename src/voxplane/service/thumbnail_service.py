"""Serialize thumbnail decoding away from the GUI and coalesce scan updates."""

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage

from voxplane.qt_export.series_thumbnail import read_series_thumbnail


@dataclass(frozen=True)
class ThumbnailRequest:
    series_uid: str
    path: Path
    frame_index: int | None = None
    source_revision: tuple | None = None
    planes_checked: bool = False

    @classmethod
    def from_scan(cls, series_uid, instance):
        facts = instance.image_facts
        index = instance.frame_index
        checked = (facts is not None and facts.kind == "SC" and not facts.reason
                   and index is not None and 0 <= index < facts.frame_count)
        return cls(series_uid, instance.path, index, instance.source_revision, checked)


class _ThumbnailJob(QRunnable):
    def __init__(self, request, reader, completed):
        super().__init__()
        self.request, self.reader, self.completed = request, reader, completed

    def run(self):
        try:
            from isotome_core.source_identity import file_revision
            expected = self.request.source_revision
            if expected and file_revision(self.request.path) != expected:
                raise ValueError("Source changed before thumbnail decode")
            path, index = self.request.path, self.request.frame_index
            if self.reader is None:
                image = read_series_thumbnail(path, index, scanned=bool(expected) and self.request.planes_checked)
            else:
                image = self.reader(path) if index is None else self.reader(path, index)
            if expected and file_revision(self.request.path) != expected:
                image = QImage()
        except Exception:
            image = QImage()  # Unsupported codecs/non-image objects retain a modality placeholder.
        self.completed.emit(self.request, image)


class ThumbnailService(QObject):
    finished = Signal(object, object)
    _completed = Signal(object, object)

    def __init__(self, parent=None, *, reader=None):
        super().__init__(parent)
        self._reader = reader
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._pending = OrderedDict()
        self._latest = {}
        self._busy = False
        self._stopped = False
        self._completed.connect(self._complete)

    @property
    def busy(self):
        return self._busy or bool(self._pending)

    def submit(self, request: ThumbnailRequest):
        if self._stopped or self._latest.get(request.series_uid) == request:
            return
        self._latest[request.series_uid] = request
        self._pending[request.series_uid] = request
        self._pump()

    def cancel(self, series_uid: str):
        """Discard queued and in-flight results for one series."""
        self._pending.pop(series_uid, None)
        self._latest.pop(series_uid, None)

    def _pump(self):
        if self._stopped or self._busy or not self._pending:
            return
        _, request = self._pending.popitem(last=False)
        self._busy = True
        self._pool.start(_ThumbnailJob(request, self._reader, self._completed))

    @Slot(object, object)
    def _complete(self, request, image):
        self._busy = False
        if not self._stopped and self._latest.get(request.series_uid) == request:
            if image.isNull():
                # Do not loop on unsupported files. A later request (such as
                # an explicit rescan) may recover from a temporary read failure.
                self._latest.pop(request.series_uid)
            self.finished.emit(request, image)
        self._pump()

    def shutdown(self):
        self._stopped = True
        self._pending.clear()
        self._latest.clear()
        self._pool.waitForDone()
