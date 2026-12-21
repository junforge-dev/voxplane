"""3D controller. Widget creation is lazy, so routing/math stay testable headlessly."""
from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property as _TextProperty
from dataclasses import replace
from functools import partial
import uuid
import logging
import numpy as np
from voxplane.core.zoom_anchor import anchored_pan
from voxplane.core.volume_edit_storage import PackedEditMask

from PySide6.QtCore import QObject, Property, Signal, Slot, QThreadPool, QTimer, Qt

from voxplane.core.volume_view import (
    VolumeViewState, rotate_drag, zoom_by, nearest_face, face_rotation, drag_volume_window,
)
from voxplane.core.volume_edit import (
    bed_keep_mask, crop_keep_mask, polygon_area, simplify_polygon,
)
from voxplane.ui.workers.volume_edit_task import VolumeEditTask
from voxplane.model import ToolType, InteractionType
from voxplane.model.render_models import VolumeLoadRequest, VolumeLoadResult
from voxplane.model.volume_models import VOLUME_DIRECTIONS, VolumeDisplayState
from voxplane.volume_presets import VOLUME_PRESETS, VOLUME_PRESET_BY_ID
from .viewport_controller import ViewportController
from .mouse_bindings import drag_interaction


class VolumeViewportController(ViewportController):
    _i18n_directionOptions = Signal()
    _i18n_editMessage = Signal()
    _i18n_errorMessage = Signal()
    _i18n_volumePresets = Signal()


    exportReadinessChanged = Signal()
    nativeWindowChanged = Signal()
    nativePreparationFinished = Signal()
    stateChanged = Signal()
    loadStateChanged = Signal()
    activeInteractionChanged = Signal()
    currentFaceChanged = Signal()
    displayStateChanged = Signal()
    editStateChanged = Signal()
    maskChanged = Signal()
    selectionChanged = Signal()
    cropModeChanged = Signal()

    def __init__(self, viewport_config, tool_controller, parent=None):
        super().__init__(viewport_config, parent)
        self._tools = tool_controller
        self.state = VolumeViewState()
        self.display_state = VolumeDisplayState()
        self._current_face = "A"
        self.volume = None
        self._window_scalar_range = None
        self._mr_task = None
        self._mr_token = 0
        self._request_id = None
        self._host = None
        self._runtime_pending = False
        self._runtime_error = False
        self._native_owner = None
        self._disposed = False
        self._drag = None
        self._load_state = "idle"
        self._error = ""
        self._bed_enabled = False
        self._bed_mask = None
        self.crop_mask = None
        self._render_mask = None
        self._edit_token = 0
        self._edit_kind = ""
        self._edit_message = ""
        self._edit_task = None
        self._mask_pending = False
        self._selection = []
        self._selection_size = None
        self._selection_state = None
        self._drawing = False
        self._crop_mode = "inside"
        self._capture_revision = 0
        for signal in (self.loadStateChanged, self.stateChanged, self.displayStateChanged,
                       self.maskChanged, self.selectionChanged):
            signal.connect(self._invalidate_capture)
        self._tools.activeInteractionChanged.connect(self._tool_changed)

    @Slot()
    def _invalidate_capture(self):
        self._capture_revision += 1

    @property
    def exportRevision(self):
        # An asynchronous capture must not follow a camera rotation, a new
        # volume/phase or a crop, even when window and zoom are unchanged.
        return self._capture_revision

    @Property(bool, notify=exportReadinessChanged)
    def exportReady(self):
        host = self._host
        return bool(not self.editBusy and host and host._active and host.frame_ready and host.surface_ready()
                    and self._capture_context_ready())

    def _capture_context_ready(self):
        return True

    def snapshot_image(self, *, directions=True):
        """Capture the native frame; optional marker suppression never changes reading state."""
        from PySide6.QtGui import QImage
        from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter
        from vtkmodules.util.numpy_support import vtk_to_numpy
        import numpy as np
        if not self.exportReady:
            raise ValueError(_msg('text.0551'))
        # A capture can precede the host's next coalesced paint.
        self._host.sync_reference()
        backend = self._host.backend
        window = backend.window
        marker_enabled = bool(backend.marker.GetEnabled())
        suppress_marker = not directions and marker_enabled
        deferred = False
        try:
            if suppress_marker:
                backend.marker.SetEnabled(False)
            if backend.render(self.state, False, self.display_state, self._render_mask) is False:
                # No frame was drawn. The new texture limit needs a worker pass.
                deferred = True
                self._host.defer_presentation()
                raise ValueError(_msg('text.0551'))
            capture = vtkWindowToImageFilter()
            capture.SetInput(window)
            capture.SetInputBufferTypeToRGB()
            # Read the completed frame, including any just-applied marker and
            # camera changes. The filter would otherwise render the volume again.
            capture.ShouldRerenderOff()
            capture.ReadFrontBufferOn()
            capture.Update()
            data = capture.GetOutput()
            width, height, _ = data.GetDimensions()
            scalars = data.GetPointData().GetScalars()
            if width <= 0 or height <= 0 or scalars is None:
                raise ValueError(_msg('text.0552'))
            pixels = vtk_to_numpy(scalars).reshape(height, width, 3)
            pixels = np.ascontiguousarray(pixels[::-1])
            return QImage(pixels.data, width, height, pixels.strides[0], QImage.Format_RGB888).copy()
        finally:
            if suppress_marker:
                backend.marker.SetEnabled(marker_enabled)
                backend.marker.InteractiveOff()
                if not deferred and backend.render(self.state, False, self.display_state, self._render_mask) is False:
                    self._host.defer_presentation()

    @Property(QObject, notify=nativeWindowChanged)
    def nativeWindow(self):
        return self._host.windowHandle() if self._host is not None else None

    @Property(str, notify=activeInteractionChanged)
    def activeInteraction(self):
        return self._tools.activeInteraction

    @Property(float, notify=stateChanged)
    def zoom(self):
        return self.state.zoom

    @Slot(float)
    def setZoom(self, zoom):
        if self._disposed or self._load_state != "ready" or not np.isfinite(zoom):
            return
        self._drag = None
        self._set_state(replace(self.state, zoom=max(0.1, min(float(zoom), 20.0))))

    def _apply_pinch_zoom(self, zoom, anchor, size):
        if not all(np.isfinite(v) and v > 0 for v in size):
            widget = self._host.vtk_widget if self._host is not None else None
            size = (max(1, widget.width()), max(1, widget.height())) if widget is not None else (1., 1.)
        # Both camera pan axes are fractions of viewport height.
        height = size[1]
        pan = anchored_pan(tuple(v * height for v in self.state.pan),
                           self.state.zoom, zoom, anchor, size)
        self._drag = None
        self._set_state(replace(self.state, zoom=zoom, pan=tuple(v / height for v in pan)))

    @Property(str, notify=loadStateChanged)
    def loadState(self):
        return self._load_state

    @Property(bool, notify=loadStateChanged)
    def canRetryVolume(self):
        return not self._disposed and self._load_state == "error" and self.volume is None

    @_TextProperty(str, notify=_i18n_errorMessage, notify_name='_i18n_errorMessage', source_notify='loadStateChanged')
    def errorMessage(self):
        return self._error

    @Property(str, notify=currentFaceChanged)
    def currentFace(self):
        return self._current_face

    @Property(str, notify=currentFaceChanged)
    def currentFaceColor(self):
        return next(d.color for d in VOLUME_DIRECTIONS if d.face == self._current_face)

    @_TextProperty('QVariantList', notify=_i18n_directionOptions, notify_name='_i18n_directionOptions')
    def directionOptions(self):
        return [dict(face=d.face, label=d.label, color=d.color) for d in VOLUME_DIRECTIONS]

    @_TextProperty('QVariantList', notify=_i18n_volumePresets, notify_name='_i18n_volumePresets')
    def volumePresets(self):
        return [dict(presetId=p.preset_id, label=p.label, group=p.group,
                     available=self._preset_available(p)) for p in VOLUME_PRESETS
                if (p.group == "MR") == self.isMrViewport]

    @Property(str, notify=displayStateChanged)
    def currentPresetId(self):
        return self.display_state.preset_id

    @Property(float, notify=displayStateChanged)
    def windowCenter(self):
        return self.display_state.window.center if self.display_state.window else 0.0

    @Property(float, notify=displayStateChanged)
    def windowWidth(self):
        return self.display_state.window.width if self.display_state.window else 0.0

    @Property(bool, constant=True)
    def supportsCtWindow(self):
        return (self.viewport_config.series_meta.modality.strip().upper() == "CT"
                and self.viewport_config.series_meta.supports_ct_analysis)

    @Property(bool, constant=True)
    def supportsGrayscaleWindow(self):
        return self.viewport_config.series_meta.modality.upper() in ("CT", "MR")

    @Property(bool, constant=True)
    def isMrViewport(self):
        return self.viewport_config.series_meta.modality.upper() == "MR"

    @Property(float, constant=True)
    def minimumWindowWidth(self):
        return .001 if self.isMrViewport else 1.

    def _default_display(self):
        if self.isMrViewport:
            return VolumeDisplayState("mr-general", self._preset_window("mr-general"))
        if self.supportsCtWindow:
            return VolumeDisplayState("aaa", VOLUME_PRESET_BY_ID["aaa"].default_window)
        return VolumeDisplayState(window=self.volume.default_window)

    def _preset_window(self, preset_id):
        if self.isMrViewport:
            if self.volume.mr_windows is None:
                from voxplane.core.mr import mr_volume_windows
                self.volume.mr_windows = mr_volume_windows(self.volume.modality_pixels)
            # MIP needs the ray extrema. Ordinary presets use the robust window.
            automatic, full = self.volume.mr_windows
            return full if preset_id == "mr-mip" else automatic
        return self.volume.default_window

    @Slot()
    def autoWindow(self):
        if not self._disposed and self._load_state == "ready" and self.isMrViewport:
            self._set_display_state(replace(self.display_state, window=self._preset_window(self.currentPresetId)))

    @Slot(float, float)
    def applyWindowPreset(self, center, width):
        if (self._disposed or self._load_state != "ready" or not self.supportsGrayscaleWindow
                or not np.isfinite([center, width]).all() or width < self.minimumWindowWidth):
            return
        from voxplane.model import WindowLevel
        self.cancel_drag()
        self._set_display_state(replace(self.display_state, window=WindowLevel(center, width)))

    def _preset_available(self, preset):
        if self.isMrViewport: return preset.group == "MR"
        return preset.group != "MR" and (not preset.ct_only or self.supportsCtWindow)

    @Property(bool, notify=editStateChanged)
    def bedRemovalEnabled(self):
        return self._bed_enabled

    @Property(bool, notify=loadStateChanged)
    def bedRemovalAvailable(self):
        return self._load_state == "ready" and self.supportsCtWindow

    @Property(bool, notify=editStateChanged)
    def editBusy(self):
        return bool(self._edit_kind) or self._mask_pending

    def set_mask_pending(self, pending):
        if self._mask_pending != pending:
            self._mask_pending = pending
            if not self._disposed:
                self.editStateChanged.emit()

    @_TextProperty(str, notify=_i18n_editMessage, notify_name='_i18n_editMessage', source_notify='editStateChanged')
    def editMessage(self):
        if self._mask_pending:
            return _msg('text.0554') if self.hasCrop else _msg('text.0553')
        return self._edit_message

    @Property(bool, notify=editStateChanged)
    def hasCrop(self):
        return self.crop_mask is not None

    @Property(str, notify=cropModeChanged)
    def cropMode(self):
        return self._crop_mode

    @property
    def selection_points(self):
        return self._selection

    @Slot(bool)
    def setBedRemovalEnabled(self, enabled):
        if self._disposed or not self.bedRemovalAvailable or self.editBusy or enabled == self._bed_enabled:
            return
        if enabled and self._bed_mask is None:
            self._start_edit("bed", bed_keep_mask, self.volume)
            return
        self._bed_enabled = bool(enabled)
        self._edit_message = ""
        self._update_mask()

    @Slot(str)
    def setCropMode(self, mode):
        if (self._disposed or self.editBusy or self._drawing
                or mode not in ("inside", "outside") or mode == self._crop_mode):
            return
        self._crop_mode = mode
        self.cropModeChanged.emit()

    def _start_edit(self, kind, function, *args):
        self._edit_token += 1
        self._edit_kind = kind
        self._edit_message = _msg('text.0553') if kind == "bed" else _msg('text.0554')
        task = VolumeEditTask(self._edit_token, kind, function, *args)
        task.signals.finished.connect(self._edit_finished, Qt.QueuedConnection)
        self._edit_task = task
        self.editStateChanged.emit()
        QThreadPool.globalInstance().start(task)

    @Slot(int, str, object, object)
    def _edit_finished(self, token, kind, mask, error):
        if self._disposed or token != self._edit_token:
            return
        self._edit_kind = ""
        self._edit_task = None
        self._edit_message = error
        if not error:
            if kind == "bed":
                self._bed_mask, self._bed_enabled = mask, True
            else:
                self.crop_mask = mask
            self._update_mask()
        else:
            self.editStateChanged.emit()

    def _cancel_edit(self):
        # A running worker owns its immutable input; a late result cannot restore
        # edits after reset, reload or disposal.
        self._edit_token += 1
        if self._edit_task is not None:
            self._edit_task.cancel()
        self._edit_kind = ""
        self._edit_message = ""
        self._edit_task = None

    @property
    def render_mask(self):
        """The immutable source masks for the current edit, kept separate for VTK."""
        return self._render_mask

    @property
    def visible_mask(self):
        """Materialize a full-resolution intersection only on an explicit array request."""
        if isinstance(self._render_mask, tuple):
            bed, crop = self._render_mask
            if isinstance(bed, PackedEditMask) or isinstance(crop, PackedEditMask):
                visible = np.empty(bed.shape, dtype=np.bool_)
                for k, plane in enumerate(visible):
                    np.logical_and(bed[k], crop[k], out=plane)
                return visible
            return np.logical_and(bed, crop)
        if isinstance(self._render_mask, PackedEditMask):
            return self._render_mask[:]
        return self._render_mask

    def _update_mask(self):
        bed = self._bed_mask if self._bed_enabled else None
        if bed is not None and self.crop_mask is not None:
            self._render_mask = bed, self.crop_mask
        else:
            self._render_mask = bed if bed is not None else self.crop_mask
        self.maskChanged.emit()
        self.editStateChanged.emit()

    def _clear_crop_selection(self):
        self._drawing = False
        self._selection = []
        self._selection_state = self._selection_size = None
        self.selectionChanged.emit()

    @Slot()
    def resetCrop(self):
        if self._disposed:
            return
        if self._edit_kind == "crop":
            self._cancel_edit()
        self.crop_mask = None
        self._clear_crop_selection()
        self._update_mask()

    def cancel_drag(self):
        self._drag = None
        self._clear_crop_selection()

    def viewport_resized(self):
        # An unfinished stroke belongs to exactly one camera/viewport.
        self.cancel_drag()

    @Slot(str)
    def setViewFace(self, face):
        if self._disposed or self._load_state != "ready" or face not in {d.face for d in VOLUME_DIRECTIONS}:
            return
        self._drag = None
        self._set_state(replace(self.state, rotation=face_rotation(face)))

    @Slot(str)
    def applyVolumePreset(self, preset_id):
        preset = VOLUME_PRESET_BY_ID.get(preset_id)
        if self._disposed or self._load_state != "ready" or preset is None or not self._preset_available(preset):
            return
        self._drag = None
        self._set_display_state(VolumeDisplayState(
            preset_id=preset_id, window=preset.default_window or self._preset_window(preset_id),
        ))

    def _set_display_state(self, state):
        if self.viewport_config.series_meta.scalar_ct and VOLUME_PRESET_BY_ID[state.preset_id].ct_only:
            state = self._default_display() if self.volume is not None else VolumeDisplayState()
        if state != self.display_state:
            self.display_state = state
            self.displayStateChanged.emit()

    @Slot(result=bool)
    def prepareNativeView(self):
        """Called by a mounted 3D page, including while its volume is decoding."""
        if self._disposed or self._load_state == "error":
            return False
        if self._host is not None:
            return True
        if self._runtime_error:
            if self._load_state == "ready":
                self.render_failed(_msg("volume.surfaceUnavailable"))
            return False
        from voxplane.ui.volume_runtime import native_runtime
        runtime = native_runtime()
        if runtime is None or runtime.ready:
            return True
        if not self._runtime_pending:
            self._runtime_pending = True
            runtime.finished.connect(self._runtime_finished, Qt.SingleShotConnection)
            runtime.start()
        return False

    @Slot(bool)
    def _runtime_finished(self, success):
        if not self._disposed:
            self._runtime_pending = False
            self._runtime_error = not success
            # Only a still-mounted page may request the native widget.
            self.nativePreparationFinished.emit()

    @Slot()
    def ensureNativeView(self):
        if self._host is not None or self._disposed:
            return
        from voxplane.ui.volume_viewport_host import VolumeViewportHost
        self._host = VolumeViewportHost(self)
        self.nativeWindowChanged.emit()
        self._host.sync_status()

    @Slot(bool)
    def setNativeVisible(self, visible):
        if self._host is not None:
            self._host.set_active(visible)
        if not visible:
            self.cancel_drag()

    @Slot(QObject)
    def acquireNativeView(self, owner):
        if self._disposed:
            return
        if self._native_owner is not owner:
            self.setNativeVisible(False)
        try:
            self.ensureNativeView()
            self._native_owner = owner
        except Exception as error:
            logging.getLogger(__name__).exception("Could not create native 3D view")
            self.render_failed(_msg('volume.surfaceUnavailable') + "\n" + error_message(error))

    @Slot(QObject)
    def nativePresentationFailed(self, owner):
        if self._native_owner is owner and not self.nativeViewAttached(owner):
            self.render_failed(_msg('volume.surfaceUnavailable'))

    @Slot(QObject)
    def releaseNativeView(self, owner):
        if self._native_owner is owner:
            self._native_owner = None
            self.setNativeVisible(False)
            self._schedule_obsolete_host_release()

    def _schedule_obsolete_host_release(self):
        host = self._host
        if (host is not None and self._native_owner is None
                and self.volume is None and not self._disposed):
            # QML clears WindowContainer.window *after* releaseNativeView.
            # A fast reload can finish before detachment. Only a host prepared
            # for the current grid can be reused by a hidden viewport.
            QTimer.singleShot(0, self, lambda: self._release_obsolete_host(host))

    def _release_obsolete_host(self, host):
        if (not self._disposed and self._host is host and not host._active
                and self._native_owner is None and not host.data_ready):
            self._dispose_native_host()

    @Slot(QObject, bool)
    def setOwnedNativeVisible(self, owner, visible):
        if self._native_owner is owner:
            self.setNativeVisible(visible)

    @Slot(QObject, result=bool)
    def nativeViewAttached(self, owner):
        return bool(self._native_owner is owner and self._host is not None
                    and not self._host.windowHandle().isTopLevel())

    def refresh_volume(self, meta):
        """Invalidate even an in-flight load and retain camera and display settings."""
        self.viewport_config = replace(self.viewport_config, series_meta=meta)
        self._request_id = None
        self.volume = self._window_scalar_range = None
        self._load_state = "idle"
        self.request_render()

    def request_first_loader(self):
        self.request_render()

    @Slot()
    def retry(self):
        if self._load_state != "loading":
            self.request_render()

    def request_render(self):
        if self._disposed or self._load_state == "loading":
            return
        self._request_id = str(uuid.uuid4())
        self._set_status("loading")
        self.renderRequested.emit(VolumeLoadRequest(
            request_id=self._request_id,
            viewport_id=self.viewportId,
            series_uid=self.viewport_config.series_uid,
        ))

    def accepts_result(self, result):
        return (isinstance(result, VolumeLoadResult) and not self._disposed
                and result.viewport_id == self.viewportId
                and result.response_id == self._request_id
                and result.series_uid == self.viewport_config.series_uid)

    def cache_window_range(self, prepared):
        from voxplane.ui.volume_texture import DisplayTexture

        if not self.supportsCtWindow or self.volume is None:
            return
        # A fusion view prepares two layers. Only use statistics from the
        # exact CT source, never the range of a preview or its fill values.
        textures = prepared if isinstance(prepared, tuple) else (prepared,)
        for texture in textures:
            if isinstance(texture, DisplayTexture):
                span = texture.span_for(self.volume.modality_pixels)
                if span is not None:
                    self._window_scalar_range = span
                    return

    def handleRenderResult(self, result: VolumeLoadResult):
        if not self.accepts_result(result):
            return
        self._request_id = None
        if self.volume is not result.volume:
            self._window_scalar_range = None
            self._cancel_mr_windows()
            self._cancel_edit()
            self._bed_enabled = False
            self._bed_mask = self.crop_mask = self._render_mask = None
            self._clear_crop_selection()
            self._update_mask()
        self.volume = result.volume
        if self.isMrViewport and self.volume.mr_windows is None:
            # Both direct 3D and the MPR reference arrive here. Keep the
            # synchronous path bounded to the equivalent of one 512² slice.
            pixels = self.volume.modality_pixels
            if pixels.size > 512 * 512:
                from voxplane.core.mr import mr_volume_windows
                if self._load_state != "loading":
                    self._set_status("loading")
                self._mr_token += 1
                task = VolumeEditTask(self._mr_token, "mr-windows", mr_volume_windows, pixels)
                task.signals.finished.connect(self._mr_windows_finished, Qt.QueuedConnection)
                self._mr_task = task
                QThreadPool.globalInstance().start(task)
                return
        self._volume_ready()

    def _cancel_mr_windows(self):
        if self._mr_task is not None:
            self._mr_task.cancel()
            self._mr_task = None

    @Slot(int, str, object, object)
    def _mr_windows_finished(self, token, kind, windows, error):
        if self._disposed or self._mr_task is None or token != self._mr_token:
            return
        self._mr_task = None
        if error:
            self._set_status("error", error)
            return
        self.volume.mr_windows = windows
        self._volume_ready()

    def _volume_ready(self):
        if self.display_state.window is None:
            self._set_display_state(self._default_display())
        self._set_status("ready")

    def handleRenderFailure(self, failure):
        if (not self._disposed and failure.viewport_id == self.viewportId
                and failure.request_id == self._request_id):
            self._request_id = None
            self._set_status("error", error_message(failure.error))

    def render_failed(self, message):
        if not self._disposed:
            self._set_status("error", message)

    def _set_status(self, state, error=""):
        # Cancelling a stroke or edit synchronously rechecks export readiness.
        # A linked view may already have discarded its previous volume.
        self._load_state, self._error = state, error
        if state == "loading":
            self._runtime_error = False
        if state != "ready":
            self._cancel_mr_windows()
            self.cancel_drag()
            self._cancel_edit()
            self.editStateChanged.emit()
        self.loadStateChanged.emit()
        if state != "ready":
            self._schedule_obsolete_host_release()

    @Slot()
    def _tool_changed(self):
        self.cancel_drag()
        if self.activeInteraction == InteractionType.VOLUME_CROP and self._crop_mode != "inside":
            self._crop_mode = "inside"
            self.cropModeChanged.emit()
        self.activeInteractionChanged.emit()

    def begin_drag(self, point, size, buttons=Qt.MouseButton.LeftButton.value):
        if not self._disposed and self._load_state == "ready":
            interaction = drag_interaction(self._tools.active_interaction, buttons, self._tools.settingsController.section("input"))
            if interaction == InteractionType.VOLUME_CROP:
                if self.editBusy:
                    return
                self._clear_crop_selection()
                self._selection_size, self._selection_state = size, self.state
                self._selection = [self._clamp_selection_point(point)]
                self._drawing = True
                self.selectionChanged.emit()
                return
            self._drag = (point, size, self.state, self.display_state, interaction)

    def _clamp_selection_point(self, point):
        return tuple(float(np.clip(v, 0, limit)) for v, limit in zip(point, self._selection_size))

    def update_drag(self, point):
        if self._drawing:
            point = self._clamp_selection_point(point)
            if np.linalg.norm(np.asarray(point)-self._selection[-1]) >= 2:
                self._selection.append(point)
                self.selectionChanged.emit()
            return
        if self._drag is None:
            return
        start, size, initial, display, tool = self._drag
        dx, dy = point[0]-start[0], point[1]-start[1]
        height = max(1, size[1])
        preferences = self._tools.settingsController.section("input")
        factor = preferences["windowSensitivity"] if tool == InteractionType.WINDOW else preferences["zoomSensitivity"] if tool == InteractionType.ZOOM else 1
        dx, dy = dx * factor, dy * factor
        if tool == InteractionType.WINDOW:
            if display.window is not None:
                if self._window_scalar_range is None and self.volume is not None and not self.isMrViewport:
                    pixels = self.volume.modality_pixels
                    self._window_scalar_range = float(np.nanmax(pixels)) - float(np.nanmin(pixels))
                preset = VOLUME_PRESET_BY_ID[display.preset_id]
                self._set_display_state(replace(display, window=drag_volume_window(
                    display.window, (dx, dy), size, mr=self.isMrViewport,
                    scalar_range=self._window_scalar_range,
                    opacity_range=tuple(p[0] for p in preset.opacity))))
            return
        if tool == InteractionType.PAN:
            state = replace(initial, pan=(initial.pan[0]+dx/height, initial.pan[1]+dy/height))
        elif tool == InteractionType.ZOOM:
            state = zoom_by(initial, -2*dy/height)
        elif tool == InteractionType.VOLUME_ROTATE:
            state = rotate_drag(initial, start, point, size)
        else:
            return
        self._set_state(state)

    def end_drag(self):
        if self._drawing:
            polygon = tuple(tuple(p) for p in simplify_polygon(self._selection))
            state, size = self._selection_state, self._selection_size
            self._clear_crop_selection()
            if (not self._disposed and self._load_state == "ready" and not self.editBusy
                    and polygon_area(polygon) >= 9):
                # Commit once on release. Workers retain the drawing camera,
                # geometry and mode even if the user subsequently changes tools.
                # A previous dense mask can vary along any viewing ray. It
                # supplies whole slabs instead of exposing NumPy strides.
                compact = not isinstance(self.crop_mask, PackedEditMask)
                self._start_edit("crop", partial(crop_keep_mask, compact=compact), self.volume.geometry,
                                 state, size, polygon, self._crop_mode, self.crop_mask)
        self._drag = None
        if self._host is not None:
            self._host.request_render(interactive=False)

    def wheel_zoom(self, angle_delta, pixel_delta):
        if self._disposed or self._load_state != "ready":
            return
        exponent = pixel_delta/200 if pixel_delta else angle_delta/600
        self._set_state(zoom_by(self.state, exponent * self._tools.settingsController.section("input")["zoomSensitivity"]))

    def _set_state(self, state):
        if state != self.state:
            self._clear_crop_selection()
            self.state = state
            face = nearest_face(state, self._current_face)
            if face != self._current_face:
                self._current_face = face
                self.currentFaceChanged.emit()
            self.stateChanged.emit()

    def reset_tool_state(self, tool):
        if self._disposed:
            return
        self._drag = None
        if tool == ToolType.PAN:
            self._set_state(replace(self.state, pan=(0.0, 0.0)))
        elif tool == ToolType.ZOOM:
            self._set_state(replace(self.state, zoom=1.0))
        elif tool in (ToolType.VOLUME_ROTATE, ToolType.VOLUME_DIRECTION):
            self._set_state(replace(self.state, rotation=VolumeViewState().rotation))
        elif tool == ToolType.WINDOW:
            self.applyVolumePreset(self.currentPresetId)
        elif tool == ToolType.VOLUME_PRESET:
            if self._load_state == "ready":
                self.applyVolumePreset(self._default_display().preset_id)
        elif tool == ToolType.VOLUME_CROP:
            self.resetCrop()

    def full_reset_losses(self):
        return ["reset.crop"] if self.hasCrop or self._edit_kind == "crop" else []

    def reset_all_view_state(self):
        if self._disposed:
            return
        self._drag = None
        self._cancel_edit()
        self._bed_enabled = False
        self.crop_mask = None
        self._clear_crop_selection()
        if self._crop_mode != "inside":
            self._crop_mode = "inside"
            self.cropModeChanged.emit()
        self._update_mask()
        self._set_state(VolumeViewState())
        if self.volume is not None and self._load_state == "ready":
            self._set_display_state(self._default_display())

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self._cancel_mr_windows()
        self._native_owner = None
        self._request_id = None
        self._drag = None
        self._cancel_edit()
        self._clear_crop_selection()
        self._dispose_native_host()
        self.volume = None
        self._bed_mask = self.crop_mask = self._render_mask = None

    def _dispose_native_host(self):
        host, self._host = self._host, None
        if host is not None:
            host.set_active(False)
            # Synchronously clear WindowContainer.window before destroying its QWidget.
            self.nativeWindowChanged.emit()
            host.dispose()
