"""Frozen encoded screenshot: the preview and saved bytes are identical."""
import base64
import errno
from pathlib import Path
from isotome_core.errors import error_code
from PySide6.QtCore import QObject, Property, Signal, Slot, QBuffer, QIODevice
from PySide6.QtGui import QImage
from voxplane.core.workspace_state import atomic_write
from voxplane.i18n.widgets import QFileDialog
from voxplane.i18n import localize, message as _msg
from voxplane.ui.file_location import reveal_path


def screenshot_error(error, *, saving=False):
    """Only show known, parameter-free messages. Paths can contain patient names."""
    code = error_code(error)
    if code in {"output.protectSource", "errors.outOfMemory"}:
        return _msg(code)
    if saving:
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            return _msg("text.0470")
        return _msg("text.0469")
    if code in {"text.0464", "text.0465", "text.0466", "text.0467",
                "text.0551", "text.0552", "screenshot.nativeUnsupported"}:
        return _msg(code)
    return _msg("text.0466")


class ScreenshotPreviewController(QObject):
    changed = Signal()
    saved = Signal(str)

    def __init__(self, parent=None, *, check_output=None):
        super().__init__(parent)
        self._check_output = check_output
        self.clear()

    @Property(bool, notify=changed)
    def ready(self): return bool(self._data)
    @Property(str, notify=changed)
    def source(self): return self._source
    @Property(str, notify=changed)
    def dimensions(self): return self._dimensions
    @Property(str, notify=changed)
    def pixelNotice(self): return self._pixel_notice
    @Property(str, notify=changed)
    def error(self): return self._error

    @Slot()
    def clear(self):
        self._data = b''
        self._pixel_notice = ''
        self._source = self._dimensions = self._error = self._path = ''
        self._options = {}
        self.changed.emit()

    def set_image(self, image, options, path, *, pixel_notice=""):
        self.clear()
        self._pixel_notice = pixel_notice
        buffer = QBuffer(); buffer.open(QIODevice.WriteOnly)
        fmt = options['format']
        if not image.save(buffer, fmt.upper(), options['jpegQuality'] if fmt == 'jpeg' else -1):
            raise ValueError('Cannot encode screenshot')
        data = bytes(buffer.data())
        source = 'data:image/'+fmt+';base64,'+base64.b64encode(data).decode('ascii')
        self._options = dict(options)
        self._path = str(path)
        self._source = source
        self._dimensions = f'{image.width()} × {image.height()} px · {fmt.upper()}'
        self._data = data
        self.changed.emit()

    def save_to(self, path):
        if not self.ready: return False
        try:
            check = (lambda: self._check_output(path)) if self._check_output else None
            atomic_write(Path(path), self._data, before_replace=check)
        except (OSError, ValueError, RuntimeError, MemoryError) as exc:
            self._error = localize(screenshot_error(exc, saving=True))
            self.changed.emit()
            return False
        if self._error:
            self._error = ''
            self.changed.emit()
        self.saved.emit(str(Path(path).resolve()))
        return True

    @Slot(result=bool)
    def save(self):
        if not self.ready: return False
        extension = 'jpg' if self._options['format'] == 'jpeg' else 'png'
        path, _ = QFileDialog.getSaveFileName(None, _msg('screenshot.export'), self._path,
                                             'JPEG (*.jpg *.jpeg)' if extension == 'jpg' else 'PNG (*.png)')
        if not path: return False
        if not Path(path).suffix: path += '.'+extension
        saved = self.save_to(path)
        if saved and self._options['revealAfter']: reveal_path(Path(path))
        return saved
