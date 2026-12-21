"""Export viewport pixels or source DICOM, anonymously by default; sources stay read-only."""
from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property as _TextProperty
from datetime import datetime
from functools import partial
from pathlib import Path
import shutil
import tempfile
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot, QRunnable, QThreadPool, QSaveFile, QIODevice, QTimer, QPointF, QRectF
from PySide6.QtGui import QPainter
from shiboken6 import isValid
from voxplane.core.series_export import ExportError, ExportSource, checked_source, verify_staged_sources, write_dicom
from PySide6.QtQuick import QQuickItem
from voxplane.ui.file_location import completed_path, reveal_path
from voxplane.settings.screenshot_presets import DEFAULTS, validate_options
from voxplane.i18n.widgets import QFileDialog
from .screenshot_preview_controller import (
    ScreenshotPreviewController, ScreenshotPreviewJob, prepare_screenshot, screenshot_error,
)


def copy_dicom_series(series, destination, cancelled=None, progress=lambda value: None, *, anonymous=False):
    """Stage a new export directory; never overwrite or partially publish an export."""
    from voxplane.core.dicom_anonymizer import Anonymizer
    destination = Path(destination)
    output = destination / ("dicom-export-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8])
    files, seen, counts, groups = [], set(), {}, {}
    for record in series:
        instances = list(record.instances)
        instances.extend(instance for phase in getattr(record, "phases", ()) for instance in phase.instances)
        for instance in instances:
            source = Path(instance.path).resolve()
            if source not in seen:
                seen.add(source)
                uid = getattr(instance, "series_instance_uid", record.series_instance_uid)
                group = groups.setdefault(uid, len(groups) + 1)
                counts[group] = counts.get(group, 0) + 1
                files.append((instance, group, counts[group]))
    anonymizer = Anonymizer() if anonymous else None
    revisions = []

    def check_cancelled():
        if cancelled and cancelled.is_set():
            raise InterruptedError(_msg('text.0450'))

    staging = Path(tempfile.mkdtemp(prefix=".dicom-export-", dir=destination))
    try:
        if not files:
            raise ValueError(_msg('text.0449'))
        if anonymizer is not None:
            for instance, _, _ in files:
                check_cancelled()
                try:
                    anonymizer.register_instance(instance)
                except ValueError as exc:
                    raise ExportError(_msg("export.patientConflict")) from exc
        for index, (instance, series_number, number) in enumerate(files):
            check_cancelled()
            folder = staging / f"series-{series_number:02d}"
            folder.mkdir(exist_ok=True)
            target = folder / f"{number:06d}.dcm"
            revisions.append(write_dicom(instance.path, target, ExportSource(instance, None), anonymizer))
            progress((index + 1) / len(files))
        verify_staged_sources(revisions, check_cancelled)
        if output.exists():
            raise FileExistsError(_msg('text.0451'))
        staging.rename(output)
        return output, len(files)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


class _ExportSignals(QObject):
    finished = Signal(object, bool, str)
    progress = Signal(float)


class _CopyJob(QRunnable):
    def __init__(self, series, destination, cancel, anonymous):
        super().__init__()
        self.series, self.destination, self.cancel = series, destination, cancel
        self.anonymous = anonymous
        self.signals = _ExportSignals()

    def run(self):
        result_path = ""
        try:
            path, count = copy_dicom_series(self.series, self.destination, self.cancel, self.signals.progress.emit, anonymous=self.anonymous)
            message, error = _msg('text.0452', value1=count), False
            result_path = completed_path(path)
        except InterruptedError:
            message, error = _msg('text.0450'), False
        except ExportError as exc:
            message, error = error_message(exc), True
        except Exception:
            message, error = _msg('text.0453'), True
        self.signals.finished.emit(message, error, result_path)


class _PixelCheckJob(QRunnable):
    """Header checks must not block the GUI when exporting a large volume."""
    def __init__(self, series, cancel):
        super().__init__()
        self.series, self.cancel = series, cancel
        self.signals = _ExportSignals()

    def run(self):
        try:
            sources = {}
            for record in self.series:
                groups = (record, *getattr(record, "phases", ()))
                for group in groups:
                    for item in group.instances:
                        key = (Path(item.path), item.source_revision, item.sop_instance_uid)
                        sources.setdefault(key, item)
            if not sources:
                raise ValueError(_msg('text.0454'))
            for item in sources.values():
                if self.cancel.is_set():
                    self.signals.finished.emit(_msg('text.0450'), False, "")
                    return
                # A new file at the same path cannot vouch for pixels cached in the view.
                with checked_source(Path(item.path), ExportSource(item, None), anonymous=True):
                    pass
            self.signals.finished.emit("", False, "")
        except ExportError as exc:
            self.signals.finished.emit(error_message(exc), True, "")
        except Exception:
            self.signals.finished.emit(_msg('text.0455'), True, "")


class ExportController(QObject):
    CAPTURE_TIMEOUT_MS = 10_000
    _i18n_message = Signal()
    _i18n_targetDescription = Signal()
    _i18n_pixelNotice = Signal()
    targetChanged = Signal()
    changed = Signal()

    def __init__(self, workspace, catalog, parent=None, *, image_provider=None):
        super().__init__(parent)
        self.workspace, self.catalog = workspace, catalog
        self._closed = False
        self._busy, self._error, self._message, self._progress = False, False, "", 0.0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._cancel = Event()
        self._job = self._grab = None
        self._png_path = ""
        self._result_path = ""
        self._grab_callback = None
        self._capture_timer = QTimer(self)
        self._capture_timer.setSingleShot(True)
        self._capture_timer.timeout.connect(self._capture_timed_out)
        self._visibility_connection = None
        self._grab_id = None
        self._png_context = None
        self._capture_properties = []
        self._png_anonymous = True
        self._png_revision = None
        self._screenshot_options = dict(DEFAULTS)
        self._preview_capture = False
        self._check_output = catalog.check_output_path if catalog is not None else None
        self._screenshot_preview = ScreenshotPreviewController(
            self, check_output=self._check_output, image_provider=image_provider)
        self._screenshot_preview.saved.connect(lambda path: self._finish(_msg("text.0471"), path=path))
        self._capture_revisions = []
        self._native_captures = []
        from .measurement_report_controller import MeasurementReportController
        self._measurement_report = MeasurementReportController(workspace, catalog, self)
        from .dicom_results_controller import DicomResultsController
        self._dicom_results = DicomResultsController(workspace,catalog,self)
        self._observed_view = None
        for name in ("activeTabChanged", "activeViewportChanged"):
            signal = getattr(workspace, name, None)
            if signal is not None:
                signal.connect(self._watch_active_view)
        signal = getattr(workspace, "loadingStatesChanged", None)
        if signal is not None:
            signal.connect(self.changed)
        self._reading_registry = getattr(workspace, "registry", workspace)
        presentation = getattr(self._reading_registry, "tabPresentationChanged", None)
        if presentation is not None:
            presentation.connect(self.targetChanged)
        for name in ("activeTabChanged", "activeViewportChanged"):
            signal = getattr(workspace, name, None)
            if signal is not None:
                signal.connect(self.targetChanged)
        self._watch_active_view()

    @_TextProperty(str, notify=_i18n_targetDescription, notify_name='_i18n_targetDescription', source_notify='targetChanged')
    def targetDescription(self):
        tab = self.workspace.activeTab
        if tab is None or not hasattr(self._reading_registry, "tab_presentation"):
            return ""
        settings = getattr(self._reading_registry.parent(), "_settings_controller", None)
        if settings and settings.section("privacy")["hideIdentity"]:
            return self._reading_registry.tab_presentation(tab, force_private=True)["tabLabel"]
        presentation = self._reading_registry.tab_presentation(tab)
        return presentation.get("tabExportTarget", presentation["tabLabel"])

    @Slot()
    def _watch_active_view(self):
        previous = self._observed_view
        if previous is not None and isValid(previous):
            for name in ("loadStateChanged", "exportReadinessChanged"):
                signal = getattr(previous, name, None)
                if signal is not None:
                    signal.disconnect(self.changed)
        self._observed_view = getattr(self.workspace, "activeViewport", None)
        if self._observed_view is not None:
            for name in ("loadStateChanged", "exportReadinessChanged"):
                signal = getattr(self._observed_view, name, None)
                if signal is not None:
                    signal.connect(self.changed)
        self.changed.emit()

    def _png_ready_to_capture(self):
        opening = getattr(self.workspace, "activeLoadState", None)
        if opening is not None and opening.status != "ready":
            return False
        viewport = self.workspace.activeViewport
        return bool(viewport is not None and isValid(viewport)
                    and getattr(viewport, "loadState", "ready") == "ready"
                    and getattr(viewport, "exportReady", True))

    @Property(bool, notify=changed)
    def canExportPng(self):
        return not self._busy and self._png_ready_to_capture()

    @Property(QObject, constant=True)
    def dicomResults(self):
        return self._dicom_results

    @Property(QObject, constant=True)
    def measurementReport(self):
        return self._measurement_report

    @Property(bool, notify=changed)
    def busy(self): return self._busy

    @Property(bool, notify=changed)
    def isError(self): return self._error

    @_TextProperty(str, notify=_i18n_message, notify_name='_i18n_message', source_notify='changed')
    def message(self): return self._message

    @Property(str, notify=changed)
    def resultPath(self): return self._result_path

    @Slot(result=bool)
    def openResultLocation(self):
        if reveal_path(self._result_path):
            return True
        self._message, self._error = _msg('text.0394'), True
        self.changed.emit()
        return False

    @Property(float, notify=changed)
    def progress(self): return self._progress

    def _start(self, message):
        self._busy, self._error, self._message, self._progress = True, False, message, 0.0
        self._result_path = ""
        self.changed.emit()

    @Slot(object, bool, str)
    def _finish(self, message, error=False, path=""):
        self._busy, self._message, self._error = False, message, error
        self._result_path = path if not error else ""
        self._release_grab()
        self._job = None
        self._png_context = None
        self._preview_capture = False
        self._capture_revisions = []
        self.changed.emit()

    def _release_grab(self):
        self._capture_timer.stop()
        if self._visibility_connection is not None:
            QObject.disconnect(self._visibility_connection)
            self._visibility_connection = None
        if self._grab is not None and isValid(self._grab) and self._grab_callback:
            self._grab.ready.disconnect(self._grab_callback)
        self._grab_id = self._grab_callback = None
        self._grab = None
        self._restore_capture()
        self._native_captures = []

    @Slot(float)
    def _set_progress(self, progress):
        self._progress = progress
        self.changed.emit()

    def current_series(self):
        tab = self.workspace.activeTab
        if not tab or self.workspace.activeTabType in ("tag", "settings", "pacs", "manual"):
            return []
        # A fusion workspace exports both source series in separate directories.
        return [record for meta in tab.tab_config.series_metas
                if (record := self.catalog.get_series(meta.series_uid)) is not None]

    @_TextProperty(str, notify=_i18n_pixelNotice, notify_name='_i18n_pixelNotice', source_notify='targetChanged')
    def pixelNotice(self):
        from voxplane.application.view_capabilities import pixel_notice
        return pixel_notice(self.current_series())

    @Slot()
    @Slot(bool)
    def exportDicom(self, anonymous=True):
        if self._busy or self._closed:
            return
        tab = self.workspace.activeTab
        generation = self.catalog.workspace_generation
        series = self.current_series()
        if not series:
            self._finish(_msg('text.0456'), True)
            return
        folder = QFileDialog.getExistingDirectory(None, _msg('text.0457'))
        if not isValid(self) or self._closed or self._busy:
            return
        if not folder:
            self._finish(_msg('text.0458'))
            return
        current = self.current_series()
        if (tab is not self.workspace.activeTab or generation != self.catalog.workspace_generation
                or len(current) != len(series) or any(a is not b for a, b in zip(current, series))):
            self._finish(_msg("inventory.changed"), True)
            return
        self.export_dicom_to(series, folder, anonymous=anonymous)

    def export_dicom_to(self, series, folder, *, anonymous=True):
        if self._busy or self._closed:
            return
        self._cancel = Event()
        self._start(_msg('text.0459'))
        self._job = _CopyJob(tuple(series), folder, self._cancel, anonymous)
        self._job.signals.finished.connect(self._finish)
        self._job.signals.progress.connect(self._set_progress)
        self._pool.start(self._job)

    @Slot(QObject, float)
    @Slot(QObject, float, bool)
    def exportPng(self, item, pixel_ratio=1.0, anonymous=True):
        self.exportScreenshot(item, item, {**DEFAULTS, 'anonymous': anonymous})

    @Property(QObject, constant=True)
    def screenshotPreview(self): return self._screenshot_preview

    def screenshot_path(self, options):
        from voxplane.ui.controller.settings_controller import resolve_settings
        settings = resolve_settings(self)
        directory = Path(settings.exportDirectory) if settings else Path.cwd()
        extension = 'jpg' if options['format'] == 'jpeg' else 'png'
        return str(directory / (options['filenamePrefix']+'.'+extension))

    @Slot(QObject, QObject, 'QVariantMap')
    def previewScreenshot(self, item, tab_item, options):
        self._export_screenshot(item, tab_item, options, preview=True)

    @Slot(QObject, QObject, 'QVariantMap')
    def exportScreenshot(self, item, tab_item, options):
        self._export_screenshot(item, tab_item, options)

    def _export_screenshot(self, item, tab_item, options, *, preview=False):
        if self._busy:
            return
        self._preview_capture = preview
        self._screenshot_preview.clear()
        try:
            self._screenshot_options = validate_options(dict(options))
        except (ValueError, TypeError) as exc:
            self._finish(str(exc), True)
            return
        options = self._screenshot_options
        anonymous = options['anonymous']
        pixel_ratio = 1.0
        if options['scope'] == 'tab':
            item = tab_item
        viewport = self.workspace.activeViewport
        if not self._png_ready_to_capture():
            self._finish(_msg('export.waitForImage'), True)
            return
        # The save dialog runs a nested event loop. Bind the destination to
        # the visible frames before it opens, including every pane of a tab.
        revision = self._capture_revision(viewport)
        revisions = list(self._visible_frames(item))
        extension = 'jpg' if options['format'] == 'jpeg' else 'png'
        path = self.screenshot_path(options)
        if not preview:
            path, _ = QFileDialog.getSaveFileName(None, _msg('text.0461'), path,
                                                 'JPEG (*.jpg *.jpeg)' if extension == 'jpg' else _msg('text.0462'))
            if not isValid(self) or self._closed or self._busy or self._screenshot_options is not options:
                return
        if not path:
            self._finish(_msg('text.0458'))
            return
        if not Path(path).suffix:
            path += "." + extension
        self._cancel = Event()
        self._png_anonymous = anonymous
        self._png_context = (viewport, item, pixel_ratio, path)
        self._png_revision = revision
        self._capture_revisions = revisions
        self._native_captures = []
        if not preview and not self._capture_current():
            self._finish(_msg('text.0464'), True)
            return
        self._start(_msg('text.0463'))
        if anonymous:
            self._job = _PixelCheckJob(tuple(self.current_series()), self._cancel)
            self._job.signals.finished.connect(self._pixel_check_finished)
            self._pool.start(self._job)
        else:
            self._capture_png()

    @Slot(object, bool, str)
    def _pixel_check_finished(self, message, error, _path=""):
        self._job = None
        if message or self._cancel.is_set():
            self._finish(message or _msg('text.0450'), error)
        else:
            self._capture_png()

    def _capture_png(self):
        viewport, item, _pixel_ratio, path = self._png_context
        try:
            if not self._capture_current():
                raise ValueError(_msg('text.0464'))
            if viewport.viewportType == "volume" and self._screenshot_options["scope"] == "viewport":
                self._save_png(viewport.snapshot_image(directions=self._screenshot_options["directions"]), path)
            elif isinstance(item, QQuickItem) and isValid(item) and item.isVisible() and item.width() > 0 and item.height() > 0:
                # Qt captures at the window's native DPR. Do not multiply the
                # target size by DPR again or reparent its PySide window wrapper.
                self._prepare_capture(item)
                self._grab = item.grabToImage()
                if self._grab is None:
                    raise ValueError(_msg('text.0466'))
                self._png_path = path
                self._grab_id = uuid4().hex
                self._grab_callback = partial(self._png_ready, self._grab_id)
                self._grab.ready.connect(self._grab_callback)
                # A scene graph can stop rendering before it signals ready.
                # Bound only that wait, not verification of the source files.
                self._visibility_connection = item.visibleChanged.connect(self._capture_visibility_changed)
                self._capture_timer.start(self.CAPTURE_TIMEOUT_MS)
            else:
                raise ValueError(_msg('text.0467'))
        except (OSError, ValueError, RuntimeError, MemoryError) as exc:
            self._finish(screenshot_error(exc), True)

    @Slot()
    def _capture_timed_out(self):
        if self._grab is not None:
            self._finish(_msg("screenshot.timeout"), True)

    @Slot()
    def _capture_visibility_changed(self):
        if self._grab is not None and not self._png_context[1].isVisible():
            self._finish(_msg("text.0464"), True)

    def _png_ready(self, grab_id):
        if self._grab is not None and grab_id == self._grab_id:
            self._capture_timer.stop()
            if (self._png_context is None
                    or not isValid(self._png_context[1]) or not self._png_context[1].isVisible()
                    or self._png_context[1].width() <= 0 or self._png_context[1].height() <= 0
                    or not self._capture_current()):
                self._finish(_msg('text.0464'), True)
                return
            image = self._grab.image()
            if self._native_captures:
                item = self._png_context[1]
                painter = QPainter(image)
                # Painter coordinates are logical pixels at the image DPR.
                sx = image.width() / image.devicePixelRatio() / item.width()
                sy = image.height() / image.devicePixelRatio() / item.height()
                for snapshot, bounds in self._native_captures:
                    painter.drawImage(QRectF(bounds.x()*sx, bounds.y()*sy, bounds.width()*sx, bounds.height()*sy), snapshot)
                painter.end()
            self._release_grab()
            self._save_png(image, self._png_path)

    def _capture_items(self, item):
        yield item
        for child in item.childItems():
            if child.isVisible():
                yield from self._capture_items(child)

    def _visible_frames(self, root):
        """Record each displayed pane, including its position in a whole-tab capture."""
        if not isinstance(root, QQuickItem) or not isValid(root):
            return
        pending = [root]
        while pending:
            item = pending.pop()
            if not item.isVisible():
                continue
            if (item.objectName() == 'volumeViewport' or
                    (item.metaObject().indexOfProperty('anonymousExport') >= 0 and
                     item.metaObject().indexOfProperty('capturingPng') >= 0)):
                view = item.property('viewportController')
                if isinstance(view, QObject):
                    yield (view, self._capture_revision(view), item, item.mapToItem(root, QPointF()),
                           item.width(), item.height(), item.property('captureOffsetY'))
                    # Overlays and individual measurement delegates share this viewport.
                    continue
            pending.extend(item.childItems())

    def _capture_revision(self, view):
        # Most 2D controllers predate exportRevision; include their rendered
        # frame identity and transforms so queued grabs cannot mix states.
        names = ('exportRevision', 'imageSource', 'sliceIndex', 'windowWidth', 'windowCenter',
                 'zoom', 'rotationDegrees', 'horizontalFlip', 'verticalFlip', 'centerX', 'centerY',
                 'panX', 'panY', 'inverted', 'activeColorMap', 'hideSensitiveInfo', 'showWindowAnnotations')
        if self._screenshot_options.get("measurements", True):
            names += ('captureOverlayRevision',)
        return tuple(getattr(view, name, None) for name in names)

    def _capture_sources_ready(self):
        item = self._png_context[1]
        if isinstance(item, QQuickItem) and not isValid(item):
            return False
        # Focusing/unfocusing a pane can change the set of visible sources
        # without changing the active viewport or any of its pixels.
        if list(self._visible_frames(item)) != self._capture_revisions:
            return False
        if any(not isValid(node) or node.property(name) != value
               for node, name, _, value in self._capture_properties):
            return False
        return all(isValid(view) and getattr(view, 'loadState', 'ready') == 'ready'
                   and getattr(view, 'exportReady', True)
                   for view, *_ in self._capture_revisions)

    def _capture_current(self):
        if self._png_context is None:
            return False
        viewport = self._png_context[0]
        return (isValid(viewport) and self.workspace.activeViewport is viewport
                and self._png_ready_to_capture() and self._capture_sources_ready()
                and self._capture_revision(viewport) == self._png_revision)

    def _prepare_capture(self, item):
        supported = False
        changes = []
        for child in self._capture_items(item):
            # A QA report can also be capturing this pane asynchronously.
            if child.property("capturingPng"):
                raise ValueError(_msg('text.0464'))
            if child.objectName() == 'volumeViewport':
                supported = True
                controller = child.property('viewportController')
                container = next((node for node in child.childItems() if node.objectName() == 'volumeWindowContainer'), None)
                if container is None or controller is None:
                    raise ValueError(_msg('screenshot.nativeUnsupported'))
                snapshot = controller.snapshot_image(directions=self._screenshot_options["directions"])
                if snapshot.isNull():
                    raise ValueError(_msg('screenshot.nativeUnsupported'))
                origin = container.mapToItem(item, QPointF(0, 0))
                self._native_captures.append((snapshot, QRectF(origin.x(), origin.y(), container.width(), container.height())))
            props = child.metaObject()
            if props.indexOfProperty('anonymousExport') >= 0:
                supported = True
            for name, value in [('anonymousExport', self._png_anonymous), ('capturingPng', True),
                                *[("capture" + key.title(), self._screenshot_options[key])
                                  for key in ('measurements','directions','scale','parameters')]]:
                if props.indexOfProperty(name) >= 0:
                    self._capture_properties.append((child, name, child.property(name), value))
                    changes.append((child, name, value))
        if not supported:
            raise ValueError(_msg('text.0465'))
        for child, name, value in changes:
            child.setProperty(name, value)

    def _restore_capture(self):
        for item, name, previous, _ in self._capture_properties:
            if isValid(item):
                item.setProperty(name, previous)
        self._capture_properties.clear()

    @Slot(object, object, object)
    def _preview_finished(self, cancel, result, error):
        if cancel is not self._cancel or not self._preview_capture:
            return
        if cancel.is_set():
            self._finish(_msg("text.0450"))
        elif error:
            self._finish(error, True)
        elif not self._capture_current():
            self._finish(_msg("text.0464"), True)
        else:
            try:
                self._screenshot_preview.publish(
                    result, self._screenshot_options, self._png_context[3], pixel_notice=self.pixelNotice)
            except (ValueError, RuntimeError, MemoryError, OSError) as exc:
                self._screenshot_preview.clear()
                self._finish(screenshot_error(exc), True)
            else:
                self._finish("")

    def _save_png(self, image, path):
        options = self._screenshot_options
        if self._preview_capture:
            try:
                self._job = ScreenshotPreviewJob(image, options, self._cancel)
                self._job.signals.finished.connect(self._preview_finished)
                self._pool.start(self._job)
            except (ValueError, RuntimeError, MemoryError, OSError) as exc:
                self._finish(screenshot_error(exc), True)
            return
        output = QSaveFile(str(path))
        try:
            image = prepare_screenshot(image, options)
            if self._check_output:
                self._check_output(path)
            if image.isNull() or not output.open(QIODevice.WriteOnly):
                self._finish(_msg('text.0469'), True)
                return
            quality = options["jpegQuality"] if options["format"] == "jpeg" else -1
            if not image.save(output, options["format"].upper(), quality):
                output.cancelWriting()
                self._finish(_msg('text.0470'), True)
                return
            # Encoding may take seconds. Recheck the destination before replacement.
            if self._check_output:
                self._check_output(path)
        except (ValueError, OSError, RuntimeError, MemoryError) as exc:
            if output.isOpen():
                output.cancelWriting()
            self._finish(screenshot_error(exc, saving=True), True)
            return
        if not output.commit():
            self._finish(_msg('text.0470'), True)
            return
        self._finish(_msg('text.0471'), path=completed_path(path))
        if options['revealAfter']:
            self.openResultLocation()

    @Slot()
    def cancel(self):
        if self._job:
            self._cancel.set()
        elif self._grab:
            self._finish(_msg('text.0450'))

    def shutdown(self):
        self._closed = True
        self._dicom_results.shutdown()
        self._measurement_report.shutdown()
        self.cancel()
        self._restore_capture()
        self._cancel.set()
        self._pool.waitForDone()
        if isinstance(self._job, ScreenshotPreviewJob):
            self._finish(_msg("text.0450"))
        self._screenshot_preview.clear()
