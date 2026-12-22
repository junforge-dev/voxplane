"""Frozen encoded screenshot: the preview and saved bytes are identical."""
import errno
from pathlib import Path
from uuid import uuid4
from isotome_core.errors import error_code
from PySide6.QtCore import QObject, Property, Signal, Slot, QBuffer, QIODevice, QRunnable, Qt
from PySide6.QtGui import QImage, QPainter
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.core.workspace_state import atomic_write
from voxplane.i18n.widgets import QFileDialog
from voxplane.i18n import localize, message as _msg
from voxplane.ui.file_location import completed_path, reveal_path


def screenshot_error(error, *, saving=False):
    """Only show known, parameter-free messages. Paths can contain patient names."""
    code = error_code(error)
    if code in {"output.protectSource", "output.importPending", "errors.outOfMemory"}:
        return _msg(code)
    if saving:
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            return _msg("text.0470")
        return _msg("text.0469")
    if code in {"text.0464", "text.0465", "text.0466", "text.0467",
                "text.0551", "text.0552", "screenshot.nativeUnsupported"}:
        return _msg(code)
    return _msg("text.0466")


def prepare_screenshot(image, options):
    if image.isNull():
        raise ValueError("Empty capture")
    # QML leaves gaps behind the light comparison headings transparent. A
    # report can have a white page, and JPEG cannot represent alpha at all.
    flatten = options.get("scope") == "tab" or options.get("format") == "jpeg"
    has_alpha = image.hasAlphaChannel()
    if options.get("anonymous", True) or (flatten and has_alpha):
        # A fresh raster excludes inherited PNG text. Paint physical pixels
        # explicitly, including when Qt returns a Retina image with DPR > 1.
        # Keep native RGB32 opaque. Its unused high byte may be zero on Metal,
        # and a direct RGB32 to ARGB32 blit would reinterpret it as alpha.
        opaque = flatten or not has_alpha
        clean = QImage(image.size(), QImage.Format_RGB32 if opaque else QImage.Format_ARGB32)
        if clean.isNull():
            raise MemoryError()
        clean.fill(Qt.black if opaque else Qt.transparent)
        with QPainter(clean) as painter:
            painter.drawImage(clean.rect(), image)
        image = clean
    elif options["size"] == "longEdge":
        # Give convertTo its own implicitly shared handle to protect the caller.
        image = QImage(image)
    if options["size"] == "longEdge":
        # Qt uses different smooth filters for RGB32 and ARGB32. Normalize
        # after compositing so privacy settings cannot change interpolation.
        image.convertTo(QImage.Format_ARGB32)
        if image.isNull() or image.format() != QImage.Format_ARGB32:
            raise MemoryError()
        edge = options["longEdge"]
        image = image.scaled(edge, edge, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if image.isNull():
            raise MemoryError()
    return image


def _encode_preview(image, options, cancel=None):
    image = prepare_screenshot(image, options)
    if cancel is not None and cancel.is_set():
        return None
    fmt = options["format"]
    buffer = QBuffer()
    if not buffer.open(QIODevice.ReadWrite) or not image.save(
            buffer, fmt.upper(), options["jpegQuality"] if fmt == "jpeg" else -1):
        raise ValueError("Cannot encode screenshot")
    if cancel is not None and cancel.is_set():
        return None
    # Decode exactly what will be saved, including lossy JPEG. Do not expose
    # image bytes to QML URLs, diagnostic messages or the shared URL cache.
    del image
    # The PySide device overload releases the GIL while the codec runs.
    # fromData can still block Python event handlers on the GUI thread.
    decoded = QImage()
    if not buffer.seek(0) or not decoded.load(buffer, fmt.upper()):
        raise ValueError("Cannot decode screenshot")
    return bytes(buffer.data()), decoded


class _PreviewSignals(QObject):
    finished = Signal(object, object, object)


class ScreenshotPreviewJob(QRunnable):
    def __init__(self, image, options, cancel):
        super().__init__()
        self.signals = _PreviewSignals()
        self.image = QImage(image)
        self.options = dict(options)
        self.cancel = cancel

    def run(self):
        result = error = None
        try:
            if not self.cancel.is_set():
                result = _encode_preview(self.image, self.options, self.cancel)
        except Exception as exc:
            error = screenshot_error(exc)
        self.signals.finished.emit(self.cancel, result, error)


class ScreenshotPreviewController(QObject):
    changed = Signal()
    saved = Signal(str)

    def __init__(self, parent=None, *, check_output=None, image_provider=None):
        super().__init__(parent)
        self._check_output = check_output
        self._provider = image_provider if image_provider is not None else DicomImageProvider()
        self._image_id = None
        self.clear()

    @Property(bool, notify=changed)
    def ready(self): return bool(self._data)
    @Property(str, notify=changed)
    def source(self): return self._source
    @Property(str, notify=changed)
    def dimensions(self): return self._dimensions
    @Property(bool, notify=changed)
    def anonymous(self): return self._options.get("anonymous", True)
    @Property(str, notify=changed)
    def pixelNotice(self): return self._pixel_notice
    @Property(str, notify=changed)
    def error(self): return self._error

    @Slot()
    def clear(self):
        if self._image_id is not None:
            self._provider.remove_image(self._image_id)
            self._image_id = None
        self._data = b''
        self._pixel_notice = ''
        self._source = self._dimensions = self._error = self._path = ''
        self._options = {}
        self.changed.emit()

    def set_image(self, image, options, path, *, pixel_notice=""):
        self.clear()
        self.publish(_encode_preview(image, options), options, path, pixel_notice=pixel_notice)

    def publish(self, result, options, path, *, pixel_notice=""):
        data, image = result
        if self._image_id is not None:
            self.clear()
        self._image_id = "capture-" + uuid4().hex
        self._provider.set_snapshot(self._image_id, image)
        self._pixel_notice = pixel_notice
        fmt = options['format']
        self._options = dict(options)
        self._path = str(path)
        self._source = "image://dicom/" + self._image_id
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
        self.saved.emit(completed_path(path))
        return True

    @Slot(result=bool)
    def save(self):
        if not self.ready: return False
        image_id = self._image_id
        reveal = self._options['revealAfter']
        extension = 'jpg' if self._options['format'] == 'jpeg' else 'png'
        path = QFileDialog.getSavePath(None, _msg('screenshot.export'), self._path,
                                       'JPEG (*.jpg *.jpeg)' if extension == 'jpg' else 'PNG (*.png)',
                                       '.' + extension, only_if_missing=True)
        # A native save dialog can run a nested event loop. Its destination
        # belongs only to the preview that was visible when it opened.
        if not path or image_id != self._image_id: return False
        saved = self.save_to(path)
        if saved and reveal: reveal_path(Path(path))
        return saved
