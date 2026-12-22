"""Own the export dialog and one cancellable background export at a time."""
from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property as _TextProperty

from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, Property, QRunnable, QThreadPool, Signal, Slot

from voxplane.qt_export.export_images import frame_image, full_range_review_image
from voxplane.core.series_export import ExportCancelled, ExportError, ExportRequest, export_series, export_sources
from voxplane.ui.file_location import reveal_path
from voxplane.ui.reading_identity import format_study_date, source_code


class _ExportJob(QRunnable):
    def __init__(self, request, cancel, progress, completed):
        super().__init__()
        self.request, self.cancel = request, cancel
        self.progress, self.completed = progress, completed

    def run(self):
        try:
            result = export_series(self.request, cancel=self.cancel, progress=self.progress.emit)
            self.completed.emit(result, "")
        except ExportCancelled:
            self.completed.emit(None, _msg('text.0441'))
        except ExportError as exc:
            self.completed.emit(None, error_message(exc))
        except Exception:
            self.completed.emit(None, _msg('text.0442'))


class _PreviewJob(QRunnable):
    def __init__(self, source, index, full_range, generation, completed, *, ct_per_frame_range=False):
        super().__init__()
        self.source, self.index = source, index
        self.full_range = full_range
        self.ct_per_frame_range = ct_per_frame_range
        self.generation, self.completed = generation, completed

    def run(self):
        from voxplane.core.pixel_codecs import decode_pixels
        from voxplane.core.series_export import checked_source
        from isotome_core.image_facts import check_presentation, pixel_identity_flag
        path = self.source.instance.path
        try:
            with checked_source(path, self.source) as (header, stream, _):
                check_presentation(header)
                pixels = decode_pixels(stream, header=header, index=self.index)
            if self.full_range:
                image = full_range_review_image(pixels, inverted=header.PhotometricInterpretation == "MONOCHROME1")
            else:
                image = frame_image(pixels, header, self.index, ct_per_frame_range=self.ct_per_frame_range)
            flag = pixel_identity_flag(header, "BurnedInAnnotation")
            status = {"YES": "yes", "NO": "no"}.get(flag, "unknown")
        except Exception:
            image, status = None, "failed"
        self.completed.emit(self.generation, image, status)


class SeriesExportController(QObject):
    _i18n_source_position = Signal()
    _i18n_preview_position = Signal()
    _i18n_projection = Signal()
    _i18n_pixelNotice = Signal()
    _i18n_message = Signal()
    _i18n_source = Signal()
    changed = Signal()
    dialogChanged = Signal()
    selectionChanged = Signal()
    sourceChanged = Signal()
    previewChanged = Signal()
    _progress = Signal(int, int)
    _completed = Signal(object, object)
    _preview_completed = Signal(int, object, str)

    def __init__(self, catalog, settings, parent=None, *, image_provider=None, workspace=None):
        super().__init__(parent)
        self._catalog, self._settings = catalog, settings
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._workspace = workspace
        self._image_provider = image_provider
        self._preview_pool = QThreadPool(self)
        self._preview_pool.setMaxThreadCount(1)
        self._generation = 0
        self._preview_url = self._preview_status = ""
        self._preview_position = None
        self._preview_facts = None
        self._preview_can_window = False
        self._preview_completed.connect(self._on_preview)
        self._cancel = Event()
        self._closing = False
        self._busy = False
        self._open = False
        self._locked = False
        self._series = None
        self._sources = ()
        self._selections = {}
        self._scope = "series"
        self._ct_per_frame_range = False
        self.dialogChanged.connect(self.selectionChanged)
        self.dialogChanged.connect(self.sourceChanged)
        settings.sectionChanged.connect(self._settings_changed)
        if workspace is not None:
            workspace.tabPresentationChanged.connect(self.sourceChanged)
            workspace.tabsChanged.connect(self.sourceChanged)
            workspace.activeTabChanged.connect(self.sourceChanged)
        self._done = self._total = 0
        self._message = self._output = ""
        self._error = False
        self._progress.connect(self._on_progress)
        self._completed.connect(self._on_completed)

    @Property(bool, notify=dialogChanged)
    def dialogOpen(self):
        return self._open

    @Property(bool, notify=dialogChanged)
    def anonymousLocked(self):
        return self._locked

    @Slot(str)
    def _settings_changed(self, section):
        if section == "privacy":
            self.sourceChanged.emit()

    @_TextProperty(str, notify=_i18n_source, notify_name='_i18n_source', source_notify='sourceChanged')
    def sourceDescription(self):
        series = self._series
        if not series:
            return ""
        if (self._settings.section("privacy")["hideIdentity"] or
                (self._workspace and self._workspace.hides_export_identity(series.series_instance_uid))):
            return _msg("export.hiddenSource", modality=series.modality or "—",
                        number=series.series_number if series.series_number is not None else "—",
                        source=source_code(series.series_instance_uid))
        return _msg("export.sourceSummary", patient=series.patient_name or "—", patientId=series.patient_id or "—",
                    date=format_study_date(series.study_date) or "—", study=series.study_description or "—",
                    number=series.series_number if series.series_number is not None else "—",
                    series=series.series_description or "—")

    @Property(str, notify=selectionChanged)
    def exportScope(self):
        return self._scope

    @Property("QStringList", notify=dialogChanged)
    def exportScopes(self):
        return list(self._selections)

    @Slot(str)
    def selectExportScope(self, scope):
        if not self._open or self._busy or scope not in self._selections or scope == self._scope:
            return
        self.clearPreview()
        self._scope = scope
        self._ct_per_frame_range = False
        self._sources = self._selections[scope]
        self._clear_outcome()
        self.selectionChanged.emit()
        self.changed.emit()

    def _clear_outcome(self):
        self._output = self._message = ""
        self._error = False
        self._done = self._total = 0

    @Slot()
    def exportOptionsChanged(self):
        # A previous destination may contain originals with identifiers.
        # Never present it as the result for the newly selected options.
        if self._busy or self._closing or not self._open or not self._sources:
            return
        if not self._message and not self._output:
            return
        self._clear_outcome()
        self.changed.emit()

    @Property(int, notify=selectionChanged)
    def sourceFileCount(self):
        return len(self._sources)

    @Property(bool, notify=selectionChanged)
    def ctRangeAvailable(self):
        return any(source.instance.ct_hu_without_voi for source in self._sources)

    @Property(bool, notify=changed)
    def ctPerFrameRange(self):
        return self._ct_per_frame_range

    @Slot(bool)
    def setCtPerFrameRange(self, enabled):
        if self._closing or not self._open or self._busy:
            return
        enabled = enabled and self.ctRangeAvailable
        if enabled != self._ct_per_frame_range:
            self._ct_per_frame_range = enabled
            self.clearPreview()
            self._clear_outcome()
            self.changed.emit()

    @_TextProperty(str, notify=_i18n_pixelNotice, notify_name='_i18n_pixelNotice', source_notify='selectionChanged')
    def pixelNotice(self):
        from voxplane.application.view_capabilities import source_pixel_notice
        return source_pixel_notice(source.instance for source in self._sources)

    @Property(int, notify=selectionChanged)
    def selectedFrameCount(self):
        return sum(len(source.frames("png")) for source in self._sources)

    def _source_position(self, instance, index):
        """Use the original order of files, even for a one-frame export."""
        facts = instance.image_facts
        sources = self._selections.get("series", ())
        if not facts or not sources:
            return ""
        number = next((i for i, s in enumerate(sources, 1) if s.instance.path == instance.path), None)
        if number is None:
            return ""
        if index is None:
            return _msg("basic.clipPosition", clip=number, clips=len(sources))
        if instance.frame_index is None and facts.kind not in ("XA", "RF"):
            return _msg("basic.stillPosition", image=number, images=len(sources)) if len(sources) > 1 else ""
        return _msg("cine.position", clip=number, clips=len(sources), frame=index + 1, frames=instance.number_of_frames)

    @_TextProperty(str, notify=_i18n_source_position, notify_name='_i18n_source_position', source_notify='selectionChanged')
    def selectionPosition(self):
        if self._scope == "series" or not self._sources:
            return ""
        item = self._sources[0].instance
        return self._source_position(item, None if self._scope == "clip" else (item.frame_index or 0))

    @_TextProperty(str, notify=_i18n_preview_position, notify_name='_i18n_preview_position', source_notify='previewChanged')
    def previewPosition(self):
        return self._source_position(*self._preview_position) if self._preview_position else ""

    @Property(int, notify=selectionChanged)
    def sourceFrameCount(self):
        return sum(len(source.frames("dicom")) for source in self._sources)

    @Property(str, notify=previewChanged)
    def previewUrl(self):
        return self._preview_url

    @Property(str, notify=previewChanged)
    def previewStatus(self):
        return self._preview_status

    @Property(bool, notify=previewChanged)
    def previewCanWindow(self):
        return self._preview_can_window

    @Property(float, notify=previewChanged)
    def previewPixelAspect(self):
        return self._preview_facts.pixel_aspect if self._preview_facts else 1.

    @_TextProperty(str, notify=_i18n_projection, notify_name='_i18n_projection', source_notify='previewChanged')
    def previewProjectionNotice(self):
        facts = self._preview_facts
        if facts and facts.planar_rgb_capture:
            return _msg("basic.checkPlanarRgb")
        if not facts or facts.kind not in ("XA", "RF") or facts.reason:
            return ""
        notice = _msg("cine.derived" if facts.derived else "cine.sourceFrame")
        if facts.has_mask_operation or facts.subtraction_requested:
            notice += " · " + _msg("cine.notSubtracted")
        return notice

    @Slot()
    def clearPreview(self):
        self._generation += 1
        self._preview_pool.clear()
        self._preview_position = None
        self._preview_facts = None
        self._preview_url = self._preview_status = ""
        self._preview_can_window = False
        if self._image_provider is not None:
            self._image_provider.remove_image("series-export-preview")
        self.previewChanged.emit()

    @Slot(str, int)
    @Slot(str, int, bool)
    def previewFrame(self, file_format, index, full_range=False):
        self.clearPreview()
        if self._closing or not self._open or self._busy or file_format not in ("png", "dicom") or index < 0:
            return
        for source in self._sources:
            indices = source.frames(file_format)
            if index < len(indices):
                self._preview_position = (source.instance, indices[index])
                self._preview_facts = source.instance.image_facts
                if source.instance.image_facts and source.instance.image_facts.reason:
                    self._preview_status = "failed"
                    self.previewChanged.emit()
                    return
                self._preview_can_window = (
                    file_format == "dicom"
                    and source.instance.photometric_interpretation in ("MONOCHROME1", "MONOCHROME2")
                )
                self._preview_status = "loading"
                self.previewChanged.emit()
                self._preview_pool.start(_PreviewJob(
                    source, indices[index], full_range and self._preview_can_window,
                    self._generation, self._preview_completed,
                    ct_per_frame_range=file_format == "png" and self._ct_per_frame_range,
                ))
                return
            index -= len(indices)

    @Slot(int, object, str)
    def _on_preview(self, generation, image, status):
        if self._closing or generation != self._generation:
            return
        if image is not None and self._image_provider is not None:
            self._image_provider.set_image("series-export-preview", image)
            self._preview_url = f"image://dicom/series-export-preview/{generation}"
        self._preview_status = status
        self.previewChanged.emit()

    @property
    def using_sources(self):
        return self._open or self._busy or self._preview_pool.activeThreadCount() > 0

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property(bool, notify=changed)
    def isError(self):
        return self._error

    @_TextProperty(str, notify=_i18n_message, notify_name='_i18n_message', source_notify='changed')
    def message(self):
        return self._message

    @Property(str, notify=changed)
    def outputDirectory(self):
        return self._output

    @Property(int, notify=changed)
    def completedCount(self):
        return self._done

    @Property(int, notify=changed)
    def totalCount(self):
        return self._total

    def _capture_selections(self, uid):
        """Freeze a committed frame when opening the dialog. Never use the slider target."""
        selections = {"series": self._sources}
        view = getattr(self._workspace, "activeViewport", None)
        if (not self._series or len(self._series.instances) < 2
                or getattr(view, "viewportType", "") != "stack" or view.viewport_config.series_uid != uid
                or not any(item.image_facts for item in self._series.instances)):
            return "series", selections
        if getattr(self._workspace.activeTab, "playing", False):
            self._workspace.activeTab.pausePlayback()
        frame = getattr(view, "_frame_meta", None)
        # Do not silently broaden an unconfirmed frame to the entire series.
        if (not getattr(frame, "image_facts", None) or view.loadState != "ready" or view.render_pending
                or frame.slice_index != view.sliceIndex or not 0 <= frame.slice_index < len(self._series.instances)
                or getattr(self._workspace.activeTab, "playing", False)):
            return "", selections
        item = self._series.instances[frame.slice_index]
        if (item.source_revision != getattr(view, "displayed_revision", None)
                or item.frame_index != frame.instance_meta.frame_index
                or item.sop_instance_uid != frame.instance_meta.sop_instance_uid):
            return "", selections
        if item.frame_index is not None:
            selections["clip"] = tuple(s for s in self._sources if s.instance.path == item.path)
        selections["frame"] = export_sources((item,))
        return "frame", selections

    @Slot(str, bool)
    def openSeries(self, uid, anonymous_locked=False):
        if self._busy or self._closing:
            return
        self.clearPreview()
        self._series = self._catalog.get_series(uid)
        self._sources = export_sources(self._series.instances) if self._series else ()
        self._scope, self._selections = self._capture_selections(uid)
        self._sources = self._selections.get(self._scope, ())
        self._locked = anonymous_locked
        self._ct_per_frame_range = False
        self._message = "" if self._selections["series"] else _msg('text.0140')
        self._error = not self._selections["series"]
        self._output = ""
        self._done = self._total = 0
        self._open = True
        self.dialogChanged.emit()
        self.changed.emit()

    @Slot()
    def closeDialog(self):
        if not self._busy:
            self._open = False
            self.clearPreview()
            self._series = None
            self._sources = ()
            self._scope, self._selections = "series", {}
            self.dialogChanged.emit()

    @Slot(str, bool)
    def startExport(self, file_format, anonymous):
        if self._busy or self._closing or not self._open:
            return
        if (file_format not in ("png", "dicom") or not self._sources
                or (self._scope == "frame" and "clip" in self._selections and file_format != "png")):
            self._message = _msg('text.0443')
            self._error = True
            self._output = ""
            self.changed.emit()
            return
        request = ExportRequest.from_sources(
            self._sources, Path(self._settings.exportDirectory), file_format, self._locked or anonymous,
            ct_per_frame_range=file_format == "png" and self._ct_per_frame_range,
        )
        self._cancel = Event()
        self._busy = True
        self._error = False
        self._output = ""
        self._message = _msg('text.0444')
        self._done = self._total = 0
        self.changed.emit()
        self._pool.start(_ExportJob(request, self._cancel, self._progress, self._completed))

    @Slot()
    def cancelExport(self):
        if self._busy:
            self._cancel.set()
            self._message = _msg('text.0445')
            self.changed.emit()

    @Slot(int, int)
    def _on_progress(self, done, total):
        if self._closing:
            return
        self._done, self._total = done, total
        if not self._cancel.is_set():
            self._message = _msg('text.0446', value1=done, value2=total)
        self.changed.emit()

    @Slot(object, object)
    def _on_completed(self, result, error):
        self._busy = False
        if self._closing:
            return
        self._output = str(result.directory) if result else ""
        self._error = result is None and getattr(error, "key", "") != "text.0441"
        self._message = (_msg("export.written", format=result.format.upper(), files=result.file_count,
                              frames=result.frame_count) if result else error)
        self.changed.emit()

    @Slot()
    def openOutputDirectory(self):
        if self._output and not reveal_path(self._output):
            self._message = _msg('text.0448')
            self._error = True
            self.changed.emit()

    def shutdown(self):
        self._closing = True
        self._cancel.set()
        self.clearPreview()
        self._preview_pool.waitForDone()
        self._pool.waitForDone()
