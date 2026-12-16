"""Prepare VTK modules once, separately from creating GUI and OpenGL objects."""
from functools import cache
import logging

from PySide6.QtCore import QObject, QThreadPool, Signal, Slot, Qt
from PySide6.QtGui import QGuiApplication


def _load_modules():
    # Register the VTK object factories. The interactor, native widget and
    # renderer are still constructed exclusively on the GUI thread.
    from voxplane.ui import volume_render_backend  # noqa: F401


class VolumeRuntime(QObject):
    finished = Signal(bool)
    _loaded = Signal(bool)

    def __init__(self):
        super().__init__()
        self._pool = QThreadPool(self)
        self._loaded.connect(self._complete, Qt.QueuedConnection)
        self._running = False
        self.ready = False

    def start(self):
        if not self.ready and not self._running:
            self._running = True
            self._pool.start(self._prepare)

    def _prepare(self):
        try:
            _load_modules()
        except Exception as error:
            logging.getLogger(__name__).warning("3D module load failed (%s)", type(error).__name__)
            self._loaded.emit(False)
        else:
            self._loaded.emit(True)

    @Slot(bool)
    def _complete(self, success):
        self._running = False
        self.ready = success
        self.finished.emit(success)

    @Slot()
    def shutdown(self):
        self._pool.waitForDone()


@cache
def native_runtime():
    app = QGuiApplication.instance()
    if app is None or app.platformName() in ("offscreen", "minimal"):
        return None
    runtime = VolumeRuntime()
    app.aboutToQuit.connect(runtime.shutdown)
    return runtime
