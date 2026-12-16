import logging
from dataclasses import replace
from threading import Event
from PySide6.QtCore import (
    QObject,
    QThread,
    QThreadPool,
    Signal,
    Slot,
)

from voxplane.core.volume_manager import VolumeManager
from voxplane.model import RenderRequest, RenderResult
from voxplane.model.render_models import PetBatchRenderRequest, PetBatchRenderResult, StackRenderResult
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker



logger = logging.getLogger(__name__)


class _StackReadAhead(QThreadPool):
    """Warm one adjacent file in the OS cache without touching the render queue."""

    def __init__(self, catalog, parent):
        super().__init__(parent)
        self.setMaxThreadCount(1)
        self.setThreadPriority(QThread.LowPriority)
        self._catalog = catalog
        self._last = {}

    def forget(self, key):
        self._last.pop(key, None)

    def reset(self):
        self._last.clear()

    def presented(self, result):
        key, uid, index = result.viewport_id, result.series_uid, result.frame_meta.slice_index
        previous = self._last.get(key)
        # Replaced grid cells can disappear without a tab close.
        if len(self._last) >= 64 and key not in self._last:
            self._last.pop(next(iter(self._last)))
        self._last[key] = (uid, index)
        if previous is None or previous[0] != uid or abs(index - previous[1]) != 1:
            return
        target = index + (index - previous[1])
        series = self._catalog.get_series(uid)
        if series is None or not (0 <= target < len(series.instances)) or index >= len(series.instances):
            return
        path = series.instances[target].path
        if path != series.instances[index].path:
            # Never queue speculation behind a slow request. No pixels or
            # headers cross threads. Normal reads still validate file revisions.
            self.tryStart(lambda: self._warm(path))

    @staticmethod
    def _warm(path):
        try:
            with path.open("rb") as stream:
                stream.read(1024 * 1024)
        except OSError:
            pass  # Report only failures on frames actually requested.


class RenderService(QObject):
    renderRequested = Signal(object)
    clearRequested = Signal(object)
    rendered = Signal(object)
    failed = Signal(object)

    def __init__(
        self,
        series_catalog: SeriesCatalog,
        volume_manager: VolumeManager,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)

        logger.info("Starting render service")

        self._thread = QThread(self)

        # Worker 不能设置 parent，因为稍后需要 moveToThread()
        self._worker = DicomRenderWorker(
            series_catalog,
            volume_manager
        )
        self._worker.moveToThread(self._thread)
        self._read_ahead = _StackReadAhead(series_catalog, self)
        self._active = {}
        self._pending = {}
        self._active_requests = {}
        self._reset_done = None
        self._closing = False

        self.renderRequested.connect(self._worker.handleRenderRequest)
        self.clearRequested.connect(self._worker.clear_caches)

        # 转发 Worker 的结果
        self._worker.render_finished.connect(self.handleRenderFinished)
        self._worker.render_failed.connect(self.handleRenderFailed)

        self._thread.finished.connect(
            self._worker.deleteLater
        )

        self._thread.start()

    def prepare_decoder(self) -> None:
        """Overlap decoder initialization with construction of the first QML window."""
        def load():
            try:
                import pydicom  # initialize the reader and its pixel plugins
            except Exception as error:
                # The regular scan will report a failure if it still cannot load.
                logger.warning("Reader preload failed (%s)", type(error).__name__)

        if not self._closing:
            # This existing low-priority pool has bounded concurrency and is
            # joined at shutdown even when the user immediately closes the app.
            self._read_ahead.tryStart(load)

    @Slot(object)
    def handleRenderFinished(self, result: RenderResult) -> None:
        key = result.viewport_id
        if self._active.get(key) != result.response_id:
            return
        self._active.pop(key, None)
        completed = self._active_requests.pop(key, None)
        cancelled = completed is not None and completed.cancel_event.is_set()
        pending = self._pending.pop(key, None)
        # Present completed interactive frames while the newest transform is
        # queued. The owner still rejects other interactions / stale settings.
        interactive = (isinstance(result, PetBatchRenderResult)
                       and result.request is not None
                       and (result.request.preview or result.request.interaction_kind == "locator"))
        if not self._closing and not cancelled and (pending is None or interactive):
            if isinstance(result, StackRenderResult) and not self._active:
                self._read_ahead.presented(result)
            self.rendered.emit(result)
        if pending is not None and not self._closing:
            self.submit(pending)

    @Slot(object)
    def handleRenderFailed(self, failure):
        key = failure.viewport_id
        if self._active.get(key) != failure.request_id:
            return
        self._active.pop(key, None)
        completed = self._active_requests.pop(key, None)
        cancelled = completed is not None and completed.cancel_event.is_set()
        pending = self._pending.pop(key, None)
        if not self._closing and not cancelled and pending is None:
            self.failed.emit(failure)
        if pending is not None and not self._closing:
            self.submit(pending)

    @Slot(object)
    def submit(self, request: RenderRequest) -> None:
        if self._closing:
            return
        if request.viewport_id in self._active:
            self._pending[request.viewport_id] = request
            active = self._active_requests.get(request.viewport_id)
            if (isinstance(active, PetBatchRenderRequest) and not active.preview
                    and isinstance(request, PetBatchRenderRequest) and request.preview):
                # A new gesture should not wait behind the previous full MIP.
                # Never cancel a running preview just because movement continues.
                active.cancel_event.set()
            return
        request = replace(request, cancel_event=Event())
        self._active_requests[request.viewport_id] = request
        self._active[request.viewport_id] = request.request_id
        logger.debug("Submitting render request: %s", request.request_id)
        self.renderRequested.emit(request)

    @Slot(object)
    def cancel(self, viewport_ids):
        """Drop queued work and stop a running volume build between source frames."""
        for key in viewport_ids:
            self._read_ahead.forget(key)
            self._pending.pop(key, None)
            request = self._active_requests.get(key)
            if request is not None:
                request.cancel_event.set()

    @property
    def retiring_sources(self):
        return (self._reset_done is not None and not self._reset_done.is_set()
                or self._read_ahead.activeThreadCount() > 0)

    def reset_workspace(self) -> None:
        """Reject late replies and queue cache retirement before any new render."""
        self.cancel(tuple(self._active_requests))
        self._active.clear()
        self._active_requests.clear()
        self._pending.clear()
        self._read_ahead.reset()
        # Clearing the dictionaries does not stop a decoder already inside a read.
        # The Qt queue orders this marker after every old request, even on rapid resets.
        self._reset_done = Event()
        self.clearRequested.emit(self._reset_done)

    @Slot()
    def shutdown(self) -> None:
        self._closing = True
        self._pending.clear()
        for request in self._active_requests.values():
            request.cancel_event.set()
        if not self._thread.isRunning():
            return
        logger.info("Stopping render service")
        self._thread.quit()
        self._thread.wait()
        self._read_ahead.waitForDone()

        logger.info("Render service stopped")
