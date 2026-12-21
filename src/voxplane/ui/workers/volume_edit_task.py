"""CPU volume operations; neither QWidget nor OpenGL objects enter the worker."""
from threading import Event

from voxplane.core.render_cancellation import check_render_cancelled, render_cancellation
from voxplane.i18n.messages import error_message
from PySide6.QtCore import QObject, QRunnable, Signal


class EditSignals(QObject):
    finished = Signal(int, str, object, object)


class VolumeEditTask(QRunnable):
    def __init__(self, token, kind, function, *args):
        super().__init__()
        self.token, self.kind = token, kind
        self.function, self.args = function, args
        self.signals = EditSignals()
        self._cancelled = Event()

    def cancel(self):
        self._cancelled.set()

    def run(self):
        try:
            with render_cancellation(self._cancelled):
                check_render_cancelled()
                result = self.function(*self.args)
                if self.kind in ("crop", "bed"):
                    from voxplane.core.volume_edit_storage import prepare_edit_storage
                    result = prepare_edit_storage(result)
        except Exception as error:
            if not self._cancelled.is_set():
                self.signals.finished.emit(self.token, self.kind, None, error_message(error))
        else:
            if not self._cancelled.is_set():
                self.signals.finished.emit(self.token, self.kind, result, "")
