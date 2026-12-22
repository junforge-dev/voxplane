"""Release completed ZIP imports after a workspace replacement, never on tab close."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import logging
from queue import SimpleQueue

from PySide6.QtCore import QObject, QTimer

from voxplane.ui.background import submit_job


class RetiredImports(QObject):
    """Keep the old store alive while the last consumers finish reading its files."""

    def __init__(self, document):
        super().__init__(document)
        self.document = document
        self._waiting = []
        self._on_exit = SimpleQueue()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="archive-cleanup")
        self._timer = QTimer(self, interval=200)
        self._timer.timeout.connect(self._collect)

    def retire(self, store):
        self._waiting.append(store)
        self._timer.start()

    def _readers_busy(self):
        doc = self.document
        app = doc.app
        thumbnails = doc.panel._thumbnail_service
        return (not doc.canCreateNew or doc.hasMissingSources
                or app.render_service.retiring_sources
                or (thumbnails is not None and thumbnails.busy)
                or doc.workspace._tag_read_service.busy
                or app.windowManager.exporting or app.seriesExportController.using_sources
                or app.workspaceResults.report.busy or app.localSegmentationController.busy
                or app.ctAnalysisController.busy or app.ctBatchController.busy)

    def _collect(self):
        if self._readers_busy():
            return
        self._timer.stop()
        catalog = self.document.app._series_catalog
        for store in self._waiting:
            # A manually located input can point into an earlier extraction.
            # Keep such exceptional sources until all sessions shut down.
            if catalog.references_directory(store._root):
                self._on_exit.put(store)
            elif submit_job(self._executor, partial(self._remove, store)) is None:
                self._on_exit.put(store)
        self._waiting.clear()

    def _remove(self, store):
        try:
            store.cleanup()
        except OSError as error:
            # A sharing violation can be temporary. Retry after shutdown.
            logging.getLogger(__name__).warning("Deferring archive cleanup (%s)", type(error).__name__)
            self._on_exit.put(store)

    def stop(self):
        self._timer.stop()
        self._executor.shutdown(wait=True)

    def cleanup(self):
        # Called only after all readers and our own cleanup worker have stopped.
        while not self._on_exit.empty():
            self._waiting.append(self._on_exit.get_nowait())
        for store in self._waiting:
            try:
                store.cleanup()
            except OSError as error:
                logging.getLogger(__name__).warning("Archive cleanup failed (%s)", type(error).__name__)
        self._waiting.clear()
