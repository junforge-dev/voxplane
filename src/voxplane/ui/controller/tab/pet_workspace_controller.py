"""One transactional render state for PET MPR and registered PET/CT tabs."""
from voxplane.i18n.messages import Message, builtin, error_message
from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property as _TextProperty
from dataclasses import replace
from functools import partial
import json
from pathlib import Path
from uuid import uuid4
from time import monotonic
from math import ceil

import numpy as np
from PySide6.QtCore import QObject, Property, Signal, Slot, QSaveFile, QIODevice, QUrl, QTimer, Qt, QRunnable, QThreadPool
from shiboken6 import isValid

from voxplane.model import (MprPlane, TabType, ToolType, ViewportConfig,
                                  TwoDViewType, WindowLevel)
from voxplane.model.render_models import PetBatchRenderRequest
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.volume_manager import VolumeBuildError, series_fingerprint
from isotome_core.errors import error_code
from isotome_core.source_identity import file_revision
from voxplane.core.pet_fusion import blend_pet_ct, pet_rgb
from voxplane.core.mpr_rotation import (move_mpr_state_center, rotate_mpr_state_3d,
                                              rotate_crosshair_state)
from voxplane.core.pet_fusion import (rigid_matrix, registration_from_parameters,
    parameters_from_registration, registration_document, load_registration_document)
from voxplane.ui.controller.viewport.controller.pet_display_controller import PetDisplayController
from voxplane.ui.controller.viewport.image_2d.pet_viewport_controller import LinkedPetViewport, PetMipViewport
from .tab_controller import TabController
from .tool_controller import ToolController
from voxplane.i18n.widgets import QFileDialog, QMessageBox


# A registration contains identifiers, two geometry fingerprints, a 4x4
# matrix and a pivot. Keep loading a legacy, extensionless file on the UI
# thread bounded even if a DICOM or an entire workspace is selected.
_REGISTRATION_LIMIT = 1024 * 1024
_REGISTRATION_BACKGROUND_BYTES = 8 * 1024 * 1024


def _file_revision(path):
    try:
        return file_revision(Path(path))
    except FileNotFoundError:
        return None


class _RegistrationSignals(QObject):
    finished = Signal(object)


class _RegistrationJob(QRunnable):
    """Read only the captured series and grids. The GUI owns dialogs and commits."""
    def __init__(self, build):
        super().__init__()
        self.build = build
        self.signals = _RegistrationSignals()

    def run(self):
        try:
            document = self.build()
        except Exception:
            document = None
        self.signals.finished.emit(document)


def _registration_object(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError(_msg("pet.registrationInvalid"))
    return fields


def _display_failure(error, fallback, *, registration_fields=()):
    # These messages also appear in exported pixels. File and decoder errors
    # can contain paths, and NumPy quotes invalid values from registration JSON.
    notice = error_message(error)
    if isinstance(notice, Message) and not notice.args:
        if not notice.values and notice.key in builtin()["messages"]:
            return notice
        # The registration reader identifies a mismatched field, never its value.
        field = notice.values.get("value1")
        if notice.key == "text.0266" and isinstance(field, str) and field in registration_fields:
            if field in ("ctSource", "petSource"):
                return _msg("pet.registrationSourceMismatch")
            return _msg("text.0266", value1=field)
    return _msg(fallback)


class PetWorkspaceController(TabController):
    _i18n_registrationStatus = Signal()
    _i18n_warning = Signal()
    settingsChanged = Signal()
    outputReadinessChanged = Signal()
    volumeViewRequested = Signal()
    snapshotCommitted = Signal(object)
    sourceClosed = Signal()

    def __init__(self, config, ct_series=None, pet_series=None, parent=None):
        self.ct_series, self.pet_series = ct_series, pet_series
        self.matrix = np.eye(4)
        self.pivot = np.zeros(3)
        self._committed_pivot = self.pivot.copy()
        self._plane = MprPlane.AXIAL
        self._compact_crosshair = True
        self._compact_overlay = True
        self._ct_window = None
        self._ct_inverted = False
        self._opacity = 0.5
        self._pet_color = "grayscale"
        self._fusion_color = "hotIron"
        self._follow_pet = self._follow_fusion = True
        self._committed_sources = (True, True)
        self._registration_active = False
        self._registration_changed = False
        self._registration_file = None
        self._latest = None
        self._last_result = None
        self._requested = None
        self._committed_request = None
        self._output_state = "idle"
        self._warning = ""
        self._error = ""
        self._syncing = False
        self._applying = False
        self._closed = False
        self._registration_interaction_id = ""
        self._registration_dragging = False
        self._locator_interaction_id = ""
        self._locator_dragging = False
        self._locator_submitted_at = 0.
        self._render_revision = 0
        self._presented_revision = -1
        super().__init__(config, parent)
        self._refine_timer = QTimer(self)
        self._refine_timer.setSingleShot(True)
        self._refine_timer.setInterval(180)
        self._refine_timer.timeout.connect(self.finishRegistrationPreview)
        self._locator_timer = QTimer(self)
        self._locator_timer.setSingleShot(True)
        self._locator_timer.setTimerType(Qt.PreciseTimer)
        self._locator_timer.timeout.connect(self._submit_locator)
        settings = self._tool_controller.settingsController
        self._palette_defaults = settings.section("colormap")
        # Retain the legacy white PET/MIP background for the initial fusion
        # layout. Subsequent explicit PET preference changes take precedence.
        if self.isFusion and self._palette_defaults["pet"] == "grayscale":
            self._palette_defaults["pet"] = "grayscale-inverted"
        self._reset_palettes()
        settings.colorMapDefaultsChanged.connect(self._palette_defaults_changed)

    def _reset_palettes(self):
        self._follow_pet = self._follow_fusion = True
        self._pet_color = self._palette_defaults["pet"]
        self._fusion_color = self._palette_defaults["fusion"]

    @Slot(object)
    def _palette_defaults_changed(self, changes):
        self._palette_defaults.update(changes)
        previous = self._pet_color, self._fusion_color
        if self._follow_pet and "pet" in changes:
            self._pet_color = changes["pet"]
        if self.isFusion and self._follow_fusion and "fusion" in changes:
            self._fusion_color = changes["fusion"]
        if previous != (self._pet_color, self._fusion_color):
            self.settingsChanged.emit()
            self.request_render()

    def restore_palettes(self, record):
        self._follow_pet = record.get("petFollowsDefault", "_pet_color" not in record) is True
        self._follow_fusion = record.get("fusionFollowsDefault", "_fusion_color" not in record) is True
        # A saved grayscale choice following a live PET change supersedes the
        # inverted initialization of a newly created fusion layout.
        if self.isFusion and self._follow_pet and record.get("_pet_color") == "grayscale":
            self._palette_defaults["pet"] = self._tool_controller.settingsController.section("colormap")["pet"]
        self._pet_color = self._palette_defaults["pet"] if self._follow_pet else record["_pet_color"]
        self._fusion_color = self._palette_defaults["fusion"] if self._follow_fusion else record["_fusion_color"]

    def _create_tool_controller(self):
        self.pet_display = PetDisplayController(self)
        self.pet_display.invalidated.connect(self._window_display_invalidated)
        self._tool_controller = ToolController(
            tab_type=TabType.PETCT_FUSION if self.isFusion else TabType.MPR,
            modality="PT", parent=self)
        self._tool_controller.activeToolChanged.connect(self._sync_registration_tool)
        self._tool_controller.activeToolChanged.connect(self._finish_pointer_interaction)
        self._tool_controller.activeInteractionChanged.connect(self._finish_pointer_interaction)
        self._tool_controller.commandRequested.connect(self._handle_tool_command)
        self._tool_controller.resetRequested.connect(self._handle_tool_reset_requested)

    def _create_viewport_dict(self):
        pet_meta = next(m for m in self._tab_config.series_metas if m.modality.upper() == "PT")
        ct_meta = next((m for m in self._tab_config.series_metas if m.modality.upper() == "CT"), None)
        roles = ("ct", "pet", "fusion", "mip") if ct_meta else ("axial", "coronal", "sagittal")
        for role in roles:
            meta = ct_meta if role == "ct" else pet_meta
            plane = TwoDViewType.PET_MIP if role == "mip" else MprPlane.AXIAL if ct_meta else MprPlane(role)
            config = ViewportConfig(str(uuid4()), self._tab_config.tab_id, plane, meta.series_uid, meta, role)
            viewport = (PetMipViewport(config, self._tool_controller, self) if role == "mip" else
                        LinkedPetViewport(config, self._tool_controller, self))
            if role != "mip":
                viewport.crosshairCenterChangeRequested.connect(self.move_center)
                viewport.crosshairRotationRequested.connect(self._rotate_plane)
                viewport.mpr3DRotationRequested.connect(self._rotate_3d)
            self._connect_playback_viewport(viewport)
            viewport.imageUpdateRequested.connect(self.imageUpdateRequested.emit)
            self._connect_scalar_display(viewport)
            self._viewport_dict[config.viewport_id] = viewport
            if not self._active_viewport_id or role == "fusion":
                self._active_viewport_id = config.viewport_id

    @Property(bool, constant=True)
    def isFusion(self):
        return self.ct_series is not None

    @Property(QObject, constant=True)
    def petController(self):
        return next(v for v in self._viewport_dict.values() if v.viewportRole not in ("ct", "mip"))

    @Property(str, notify=settingsChanged)
    def plane(self):
        return self._plane.value

    @Slot()
    def openVolumeView(self):
        if self.isFusion and self.ready:
            self.volumeViewRequested.emit()

    @Property(bool, notify=settingsChanged)
    def compactCrosshair(self):
        return self._compact_crosshair

    @Slot(bool)
    def setCompactCrosshair(self, compact):
        self._compact_crosshair = bool(compact)
        self.settingsChanged.emit()

    @Property(bool, notify=settingsChanged)
    def compactOverlay(self):
        return self._compact_overlay

    @Slot(bool)
    def setCompactOverlay(self, compact):
        self._compact_overlay = bool(compact)
        self.settingsChanged.emit()

    @Property(bool, notify=settingsChanged)
    def ctInverted(self):
        return self._ct_inverted

    @Slot()
    def toggleCtInverted(self):
        if self.isFusion and not self._closed and self._ct_window is not None:
            self._ct_inverted = not self._ct_inverted
            self.settingsChanged.emit()
            self._window_display_invalidated()

    @Property(float, notify=settingsChanged)
    def ctCenter(self):
        return self._ct_window.center if self._ct_window else 40.

    @Property(float, notify=settingsChanged)
    def ctWidth(self):
        return self._ct_window.width if self._ct_window else 400.

    @Property(float, notify=settingsChanged)
    def opacity(self):
        return self._opacity

    @Property(str, notify=settingsChanged)
    def petColorMap(self):
        return self._pet_color

    @Property(str, notify=settingsChanged)
    def fusionColorMap(self):
        return self._fusion_color

    @Property(bool, notify=settingsChanged)
    def ready(self):
        return self._last_result is not None

    @Property(bool, notify=outputReadinessChanged)
    def outputReady(self):
        """All linked panes show the final result for the current request."""
        return self._output_state == "ready" and not self._closed

    @Property(bool, notify=outputReadinessChanged)
    def reconstructionPending(self):
        return self._output_state == "pending" and not self._closed

    @Slot()
    def retryReconstruction(self):
        if self._output_state == "error":
            self.request_render()

    @property
    def registration_pending(self):
        """Only a completed transform may enter undo, recovery or a retained tab."""
        if not self.isFusion:
            return False
        request = self._committed_request
        if request is None:
            return self._registration_changed
        return (not np.array_equal(self.matrix.ravel(), request.transform)
                or not np.array_equal(self.pivot, self._committed_pivot))

    def _set_output_state(self, state, *, grid_changed=False):
        if self._output_state == state and not grid_changed:
            return
        self._output_state = state
        for view in self._viewport_dict.values():
            if not self.outputReady and view.measurementController.has_active_transaction:
                view.cancelMeasurement()
            view.textAnnotationController.set_placement_enabled(self.outputReady)
            view.cursorController.set_pending(not self.outputReady)
        self.outputReadinessChanged.emit()

    @_TextProperty(str, notify=_i18n_warning, notify_name='_i18n_warning', source_notify='settingsChanged')
    def warning(self):
        if self._warning and self._error:
            return self._warning + "\n" + self._error
        return self._error or self._warning

    @property
    def ct_description(self):
        return _msg('series.sourceLabel', patient=self.ct_series.patient_name,
                    description=self.ct_series.series_description or _msg('text.0559')) if self.ct_series else ""

    @property
    def pet_description(self):
        return _msg('series.sourceLabel', patient=self.pet_series.patient_name,
                    description=self.pet_series.series_description or _msg('text.0560')) if self.pet_series else ""

    @Property(bool, notify=settingsChanged)
    def registrationActive(self):
        return self._registration_active

    @_TextProperty(str, notify=_i18n_registrationStatus, notify_name='_i18n_registrationStatus', source_notify='settingsChanged')
    def registrationStatus(self):
        if not self.isFusion:
            return ""
        if self._registration_changed and self._registration_dragging:
            return _msg('text.0561')
        if self._registration_changed:
            return _msg('text.0562')
        return ""

    @Property('QVariantList', notify=settingsChanged)
    def registrationParameters(self):
        translation, angles = parameters_from_registration(self.matrix, self.pivot)
        return [float(x) for x in (*translation, *angles)]

    def contains_viewport(self, viewport_id):
        return viewport_id == self._tab_config.tab_id or super().contains_viewport(viewport_id)

    def accepts_render_result(self, result):
        if self._closed:
            return False
        if result.response_id == self._latest:
            return True
        request = result.request
        # Only earlier transforms from the same gesture may be presented.
        # Any change of plane, unit, palette, window or tool ends this context.
        return bool(request and request.interaction_id
                    and ((request.preview and request.interaction_id == self._registration_interaction_id)
                         or (request.interaction_kind == "locator"
                             and request.interaction_id == self._locator_interaction_id))
                    and request.revision > self._presented_revision)

    def refresh_pet_series(self, change, meta, reconstruction):
        # PET planes, MIP and linked 3D are one render transaction. Sending a
        # generic single-plane MPR request would bypass unit and transform state.
        if self.pet_series.series_instance_uid == change.uid:
            self.pet_series = change.current
        else:
            self.ct_series = change.current
        for view in self._viewport_dict.values():
            if view.viewport_config.series_uid == change.uid:
                view.viewport_config = replace(view.viewport_config, series_meta=meta)
        if change.grid_changed:
            # A registration refinement can roll back within one grid. Once
            # either source has grown, the old volume and its geometry can no
            # longer be used for output, even if the new render fails.
            self._committed_request = None
            self._last_result = None
            if self._mpr_layout is not None:
                self._mpr_layout.invalidate_grid(meta)
            if not self.isFusion or self.ct_series.series_instance_uid == change.uid:
                self._initial_mpr_state = reconstruction.initial_state()
                self._target_mpr_state = reconstruction.expanded_state(self._target_mpr_state)
            self._set_output_state("pending", grid_changed=True)
            self.settingsChanged.emit()
            self.request_render()

    def retry_initial_load(self):
        self.init_render()

    def init_render(self):
        self.request_render()

    def request_render(self, *, preview=False, finish_preview=False, locator=False, locator_final=False):
        if self._closed or self._applying:
            return
        if self._mpr_layout is not None:
            self._mpr_layout.begin_volume_request()
            self._mpr_layout.sync_state()
        if not locator:
            self._clear_locator_context()
        if not preview and not finish_preview:
            self._registration_interaction_id = ""
            self._refine_timer.stop()
        elif preview and not self._registration_interaction_id:
            self._registration_interaction_id = str(uuid4())
        self._render_revision += 1
        self._latest = str(uuid4())
        state = self.pet_display.target
        self._requested = PetBatchRenderRequest(
            request_id=self._latest, viewport_id=self._tab_config.tab_id,
            series_uid=self.pet_series.series_instance_uid,
            ct_series_uid=self.ct_series.series_instance_uid if self.ct_series else None,
            viewports=tuple((v.viewportRole, v.viewportId) for v in self._viewport_dict.values()),
            state=self._target_mpr_state, plane=self._plane,
            value_unit=state.meta.unit_id if state else None,
            pet_window=self.pet_display.request_window, ct_window=self._ct_window,
            ct_inverted=self._ct_inverted,
            transform=tuple(self.matrix.ravel()), opacity=self._opacity,
            pet_color_map=self._pet_color, fusion_color_map=self._fusion_color,
            preview=preview, interaction_id=self._registration_interaction_id,
            revision=self._render_revision,
            interaction_kind="locator" if locator else "registration" if self._registration_interaction_id else "",
            interaction_final=locator_final or finish_preview)
        if locator:
            self._requested = replace(self._requested, interaction_id=self._locator_interaction_id)
        self._set_output_state("pending")
        self.renderRequested.emit(self._requested)

    def _slice_playback_busy(self, viewport):
        return self._applying or self._requested != self._committed_request

    def handleRenderResult(self, result):
        if not self.accepts_render_result(result):
            return
        self._applying = True
        try:
            request = result.request or self._requested
            self._presented_revision = request.revision
            intermediate = request.preview or (request.interaction_kind == "locator" and not request.interaction_final)
            if not intermediate:
                self._last_result = result
                self._committed_request = request
                self._committed_pivot = self.pivot.copy()
                self._committed_sources = self._follow_pet, self._follow_fusion
                self._target_mpr_state = result.state
                if self._mpr_layout is not None:
                    self._mpr_layout.accept_volume(result.pet_volume)
                    self._mpr_layout.sync_state()
                if self._initial_mpr_state is None:
                    self._initial_mpr_state = result.state
                self.pet_display.accept(result.pet_volume.pixel_value_meta, result.pet_window)
                self._ct_window = result.ct_window
                self._warning, self._error = result.warning, ""
            for frame in result.frames:
                v = self._viewport_dict[frame.viewport_id]
                if isinstance(v, LinkedPetViewport):
                    v.apply_mpr_state(self._target_mpr_state or result.state)
                    v._ct_pixels = result.ct_samples if v.viewportRole == "fusion" else None
                    v.measurementController.secondary_pixels = v._ct_pixels
                v.handleRenderResult(frame)
            self._sync_registration_tool()
            self.settingsChanged.emit()
            if not intermediate:
                self.snapshotCommitted.emit(result)
        finally:
            self._applying = False
        if not intermediate and self._latest == request.request_id:
            self._set_output_state("ready")

    @staticmethod
    def render_failure_message(error):
        if isinstance(error, OSError):
            return _msg("viewer.sourceUnavailable")
        return _display_failure(error, "pet.renderFailed")

    @staticmethod
    def source_invalid(error):
        return isinstance(error, OSError) or error_code(error) in ("results.changedSource", "viewer.sourceUnavailable")

    def _retire_failed_result(self, notice):
        # Neither the 2D panes nor an already open 3D tab may use this grid.
        had_grid = self._last_result is not None
        self._warning, self._error = "", notice
        self._latest = self._last_result = self._committed_request = None
        if self._mpr_layout is not None:
            layout = self._mpr_layout
            if had_grid:
                layout.invalidate_grid(layout.volumeViewport.viewport_config.series_meta)
            layout.fail_missing_volume(notice)
        for view in self._viewport_dict.values():
            view.discard_failed_frame()
            self.imageRemovalRequested.emit(view.viewportId)
            view._set_load_state("error", notice)
        self._set_output_state("error")

    def handleRenderFailure(self, failure):
        if failure.request_id != self._latest or self._closed:
            return
        self.pausePlayback()
        self.pet_display.fail()
        self._latest = None
        self._registration_interaction_id = ""
        self._registration_dragging = False
        self._clear_locator_context()
        self._refine_timer.stop()
        for v in self._viewport_dict.values():
            if isinstance(v, (LinkedPetViewport, PetMipViewport)):
                v._registration_drag = None
        if self._last_result is None or self.source_invalid(failure.error):
            self._retire_failed_result(self.render_failure_message(failure.error))
            self.settingsChanged.emit()
            return
        if self._committed_request is not None:
            request = self._committed_request
            # A failed refinement restores the entire transaction. Otherwise
            # playback still waits for a request that can never complete.
            self._requested = request
            self._presented_revision = request.revision
            self.matrix = np.asarray(request.transform).reshape(4, 4).copy()
            self.pivot = self._committed_pivot.copy()
            self._registration_changed = not np.allclose(self.matrix, np.eye(4))
            self._plane = request.plane
            self._ct_window = self._last_result.ct_window
            self._ct_inverted = request.ct_inverted
            self._target_mpr_state = self._last_result.state
            self._opacity = request.opacity
            self._pet_color = request.pet_color_map
            self._fusion_color = request.fusion_color_map
            self._follow_pet, self._follow_fusion = self._committed_sources
            for frame in self._last_result.frames:
                v = self._viewport_dict[frame.viewport_id]
                if isinstance(v, LinkedPetViewport):
                    if self.isFusion:
                        v.set_plane(request.plane)
                    v.apply_mpr_state(self._target_mpr_state)
                    v._ct_pixels = self._last_result.ct_samples if v.viewportRole == "fusion" else None
                    v.measurementController.secondary_pixels = v._ct_pixels
                v.handleRenderResult(frame)
        self._error = self.render_failure_message(failure.error)
        for v in self._viewport_dict.values():
            v._set_load_state("ready", self._error)
        self._set_output_state("ready")
        self.settingsChanged.emit()

    def _sync_locator_positions(self):
        if self._mpr_layout is not None:
            self._mpr_layout.sync_state()
        for viewport in self._viewport_dict.values():
            if isinstance(viewport, LinkedPetViewport):
                viewport.apply_mpr_state(self._target_mpr_state)
            else:
                viewport.crosshairImagePositionChanged.emit()

    def _clear_locator_context(self):
        was_dragging = self._locator_dragging
        self._locator_interaction_id = ""
        self._locator_dragging = False
        self._locator_timer.stop()
        if was_dragging:
            for viewport in self._viewport_dict.values():
                viewport._locator_drag = None
                viewport.clearLocatorPress()

    def begin_locator_drag(self):
        self._locator_timer.stop()
        self._locator_interaction_id = str(uuid4())
        self._locator_dragging = True
        self._locator_submitted_at = 0.
        # A result from before the press cannot replace the new target.
        self._latest = None
        self._set_output_state("pending")

    @Slot()
    def _submit_locator(self):
        if self._locator_dragging:
            self._locator_submitted_at = monotonic()
            self.request_render(locator=True)

    def finish_locator_drag(self):
        self._locator_timer.stop()
        if self._locator_dragging:
            self._locator_dragging = False
            self.request_render(locator=True, locator_final=True)

    @Slot()
    def _finish_pointer_interaction(self):
        self.finish_locator_drag()
        for viewport in self._viewport_dict.values():
            viewport._locator_drag = None
            viewport.clearLocatorPress()
            if viewport._active_drag_operation is not None:
                viewport._active_drag_operation.cancel()
            viewport._active_drag_operation = None
            viewport._active_drag_start_position = None
            viewport._fusion_window_target = None

    @Slot(object)
    def move_center(self, center):
        if self._target_mpr_state is None:
            return
        self._target_mpr_state = move_mpr_state_center(self._target_mpr_state, center)
        self._sync_locator_positions()
        if self._locator_dragging:
            remaining = .033 - (monotonic() - self._locator_submitted_at)
            if remaining <= 0:
                self._locator_timer.stop()
                self._submit_locator()
            elif not self._locator_timer.isActive():
                self._locator_timer.start(ceil(remaining * 1000))
        else:
            self.request_render()

    @Slot(object, float)
    def _rotate_plane(self, plane, angle):
        if self._target_mpr_state:
            self._target_mpr_state = rotate_crosshair_state(self._target_mpr_state, plane, angle)
            self.request_render()

    @Slot(object, float)
    def _rotate_3d(self, axis, angle):
        if self._target_mpr_state:
            self._target_mpr_state = rotate_mpr_state_3d(self._target_mpr_state, axis, angle)
            self.request_render()

    @Slot(str)
    def setPlane(self, value):
        if not self.isFusion or value not in {p.value for p in MprPlane}:
            return
        self._plane = MprPlane(value)
        for v in self._viewport_dict.values():
            if isinstance(v, LinkedPetViewport):
                v.set_plane(self._plane)
        self.settingsChanged.emit()
        self.request_render()

    @Slot(float, float)
    def setCtWindow(self, center, width):
        if np.isfinite([center, width]).all():
            self.set_ct_window(WindowLevel(center, max(self.ctMinimumWindowWidth, width)))

    @Property(float, notify=settingsChanged)
    def ctMinimumWindowWidth(self):
        volume = self._last_result.ct_volume if self._last_result else None
        return volume.representative_instance_meta.minimum_window_width(1.) if volume else 1.

    @Slot()
    def _window_display_invalidated(self):
        if self.pet_display.pending:
            self.request_render()
            return
        target = self.pet_display.target
        ct_volume = self._last_result.ct_volume if self._last_result else None
        ct_voi = ct_volume.representative_instance_meta.voi_lut_function if ct_volume else "LINEAR_EXACT"
        ct_inverted = (ct_volume.representative_instance_meta.grayscale_inverted(self._ct_inverted)
                       if ct_volume else self._ct_inverted)
        for view in self._viewport_dict.values():
            pixels = view._modality_pixel
            if pixels is None:
                continue
            if view.viewportRole == "ct":
                image = DicomLoader.apply_window(pixels, self._ct_window, ct_inverted,
                                                 self.ctMinimumWindowWidth, voi_lut_function=ct_voi)
                view._state = replace(view._state, window=self._ct_window, inverted=self._ct_inverted)
            else:
                if target is None or view._frame_meta.pixel_value_meta.unit_id != target.meta.unit_id:
                    continue
                gray = DicomLoader.apply_window(pixels, target.window, False, target.minimum)
                if view.viewportRole == "fusion":
                    if view._ct_pixels is None:
                        continue
                    ct_gray = DicomLoader.apply_window(view._ct_pixels, self._ct_window, ct_inverted,
                                                       self.ctMinimumWindowWidth, voi_lut_function=ct_voi)
                    image = blend_pet_ct(ct_gray, gray, pixels, self._opacity, self._fusion_color)
                else:
                    image = gray if self._pet_color == "grayscale" else pet_rgb(gray, self._pet_color)
            view.present_display_image(image)
            view.overlayChanged.emit()
        self.request_render()

    def set_ct_window(self, window):
        self._ct_window = window
        self.settingsChanged.emit()
        self._window_display_invalidated()

    @Slot(float)
    def setOpacity(self, value):
        if np.isfinite(value):
            self._opacity = float(np.clip(value, 0, 1))
            self.settingsChanged.emit()
            self.request_render()

    @Property(bool, notify=settingsChanged)
    def petFollowsDefault(self):
        return self._follow_pet

    @Property(bool, notify=settingsChanged)
    def fusionFollowsDefault(self):
        return self._follow_fusion

    def _select_palette(self, fusion, value, follow):
        from voxplane.core.color_maps import COLOR_MAPS
        if value not in COLOR_MAPS or self._closed:
            return
        previous = self._fusion_color if fusion else self._pet_color
        if fusion:
            self._fusion_color, self._follow_fusion = value, follow
        else:
            self._pet_color, self._follow_pet = value, follow
        self.settingsChanged.emit()
        if value != previous:
            self.request_render()
        elif self._requested == self._committed_request:
            self._committed_sources = self._follow_pet, self._follow_fusion

    @Slot(str)
    def setPetColorMap(self, value):
        self._select_palette(False, value, False)

    @Slot(str)
    def setFusionColorMap(self, value):
        self._select_palette(True, value, False)

    @Slot(bool)
    def followColorMap(self, fusion):
        self._select_palette(fusion, self._palette_defaults["fusion" if fusion else "pet"], True)

    def synchronize_view(self, origin):
        if not self.isFusion or self._syncing or self._applying or origin.viewportRole == "mip":
            return
        self._syncing = True
        try:
            fields = ("zoom", "pan_x", "pan_y", "rotation_degrees", "horizontal_flip", "vertical_flip")
            for v in self._viewport_dict.values():
                if v is origin or v.viewportRole == "mip" or v.viewportType != origin.viewportType:
                    continue
                v._state = replace(v._state, **{f: getattr(origin._state, f) for f in fields})
                v.transformChanged.emit()
                v.directionLabelsChanged.emit()
                v.overlayChanged.emit()
        finally:
            self._syncing = False

    @Slot(bool)
    def setRegistrationActive(self, enabled):
        if not self.isFusion or (enabled and not self.ready):
            return
        if enabled:
            self._tool_controller.activateTool(ToolType.REGISTRATION.value)
        elif self._tool_controller.activeTool == ToolType.REGISTRATION:
            self._tool_controller.activateTool(ToolType.CT_WINDOW.value)
        self._sync_registration_tool()

    @Slot()
    def _sync_registration_tool(self):
        enabled = bool(self.isFusion and self.ready
                       and self._tool_controller.activeTool == ToolType.REGISTRATION)
        if enabled == self._registration_active:
            return
        if not enabled and self._registration_interaction_id:
            self.finishRegistrationPreview()
        if enabled:
            self.pivot = np.asarray(self._target_mpr_state.frame.center_patient)
            # Activating the tool rebases parameter display without rendering.
            if self.outputReady:
                self._committed_pivot = self.pivot.copy()
        self._registration_active = enabled
        for v in self._viewport_dict.values():
            v.cancelMeasurement()
            if isinstance(v, (LinkedPetViewport, PetMipViewport)):
                v._registration_drag = None
                v._locator_drag = None
                v.clearLocatorPress()
            v.overlayChanged.emit()
        self.settingsChanged.emit()

    def begin_registration_drag(self):
        self._refine_timer.stop()
        self._registration_interaction_id = str(uuid4())
        self._registration_dragging = True

    @Slot()
    def finishRegistrationPreview(self):
        self._refine_timer.stop()
        self._registration_dragging = False
        if self._registration_interaction_id:
            self.request_render(finish_preview=True)

    def set_registration(self, matrix, *, preview=False):
        self.matrix = rigid_matrix(matrix)
        self._registration_changed = True
        self.settingsChanged.emit()
        self.request_render(preview=preview)
        if preview and not self._registration_dragging:
            self._refine_timer.start()

    @Slot(int, float)
    def setRegistrationParameter(self, index, value):
        if not self.isFusion or not self.ready or not 0 <= index < 6 or not np.isfinite(value):
            return
        values = self.registrationParameters
        values[index] = value
        self.set_registration(registration_from_parameters(values[:3], values[3:], self.pivot), preview=True)

    @Slot('QVariantList')
    def setRegistrationParameters(self, values):
        if not self.isFusion or not self.ready or not self.registrationActive or len(values) != 6:
            return
        try:
            parameters = np.asarray(values, dtype=float)
        except (TypeError, ValueError):
            return
        if parameters.shape != (6,) or not np.all(np.isfinite(parameters)) or np.any(np.abs(parameters) > 10000):
            return
        self._refine_timer.stop()
        self.set_registration(registration_from_parameters(parameters[:3], parameters[3:], self.pivot))

    @Slot()
    def centerAlign(self):
        if not self.isFusion or not self.ready:
            return
        result = self._last_result
        matrix = self.matrix.copy()
        matrix[:3, 3] = (np.asarray(result.ct_volume.geometry.center_patient)
                        - matrix[:3, :3] @ result.pet_volume.geometry.center_patient)
        self.set_registration(matrix)

    @Slot()
    def resetRegistration(self):
        self.matrix = np.eye(4)
        self._registration_changed = False
        self.settingsChanged.emit()
        self.request_render()

    def _registration_builder(self):
        if not self.isFusion or not self.ready:
            raise ValueError(_msg('text.0563'))
        return partial(registration_document, self._last_result.ct_volume, self._last_result.pet_volume,
                       self.ct_series.frame_of_reference_uid, self.pet_series.frame_of_reference_uid,
                       self.matrix.copy(), self.pivot.copy(), ct_series=self.ct_series, pet_series=self.pet_series)

    def _document(self):
        return self._registration_builder()()

    @Property(bool, notify=settingsChanged)
    def registrationFileBusy(self):
        return self._registration_file is not None

    def _registration_guard(self):
        request = self._committed_request
        # Entering manual registration can rebase the pivot without a new render.
        tool_active = self.registrationActive
        pivot = self.pivot.copy()
        owner = self.parent()
        was_active = getattr(owner, "activeTab", None) is self
        catalog = getattr(owner, "_series_catalog", None)
        unchanged = catalog.source_check([request.series_uid, request.ct_series_uid]) if catalog else None
        return lambda: (self.outputReady and self._committed_request is request
                        and self.registrationActive == tool_active and np.array_equal(self.pivot, pivot)
                        and (not was_active or getattr(owner, "activeTab", None) is self)
                        and (not unchanged or unchanged()))

    def _registration_dialog(self, *, save):
        if not self.isFusion or not self.outputReady or self.registrationFileBusy:
            return
        current = self._registration_guard()
        if save:
            path = QFileDialog.getSavePath(None, _msg('text.0564'), "petct-registration.json",
                                           "JSON (*.json)", ".json")
        else:
            path, _ = QFileDialog.getOpenFileName(None, _msg('text.0565'), "", _msg("pet.registrationFilter"))
        if not path or not isValid(self) or self._closed or self.registrationFileBusy:
            return
        if not current():
            self._error = _msg("pet.registrationChanged")
            self.settingsChanged.emit()
            return
        result = self._last_result
        size = result.ct_volume.modality_pixels.nbytes + result.pet_volume.modality_pixels.nbytes
        if (size < _REGISTRATION_BACKGROUND_BYTES and
                len(self.ct_series.instances) + len(self.pet_series.instances) < 256):
            if save:
                self.save_registration_to(path)
            else:
                self.load_registration_from(path)
            return
        try:
            revision = _file_revision(path)
        except OSError:
            self._error = _msg("pet.registrationSaveFailed" if save else "pet.registrationReadFailed")
            self.settingsChanged.emit()
            return
        job = _RegistrationJob(self._registration_builder())
        job.signals.finished.connect(self._registration_checked, Qt.QueuedConnection)
        self._registration_file = path, save, current, revision
        QThreadPool.globalInstance().start(job)
        self.settingsChanged.emit()

    @Slot(object)
    def _registration_checked(self, document):
        if self._closed or not self._registration_file:
            return
        path, save, current, revision = self._registration_file
        try:
            if not current() or _file_revision(path) != revision:
                self._error = _msg("pet.registrationChanged")
            elif document is None:
                self._error = _msg("pet.registrationVerifyFailed")
            elif save:
                self.save_registration_to(path, document=document)
            else:
                self.load_registration_from(path, expected=document)
        except OSError:
            self._error = _msg("pet.registrationSaveFailed" if save else "pet.registrationReadFailed")
        finally:
            self._registration_file = None
            if isValid(self) and not self._closed:
                self.settingsChanged.emit()

    @Slot()
    def saveRegistration(self):
        self._registration_dialog(save=True)

    def _verify_registration_sources(self):
        # The file dialog can outlive an external replacement with no catalog
        # update. Use the same file versions that supplied the rendered grids.
        result = self._last_result
        if result is None or not self.isFusion:
            raise ValueError(_msg("pet.registrationChanged"))
        notice = _msg("results.changedSource")
        try:
            if all(series_fingerprint(series, verify_sources=True) == volume.fingerprint
                   for series, volume in ((self.ct_series, result.ct_volume), (self.pet_series, result.pet_volume))):
                return
        except OSError:
            notice = _msg("viewer.sourceUnavailable")
        except VolumeBuildError:
            pass  # A file no longer matches its scan revision.
        self.pausePlayback()
        self._retire_failed_result(notice)
        raise ValueError(notice)

    def save_registration_to(self, path, *, document=None):
        try:
            if not self.outputReady:
                raise ValueError(_msg("pet.registrationChanged"))
            catalog = getattr(self.parent(), "_series_catalog", None)
            if catalog is not None:
                catalog.check_output_path(path)
            data = json.dumps(self._document() if document is None else document, ensure_ascii=False, indent=2).encode()
            if len(data) > _REGISTRATION_LIMIT:
                raise ValueError(_msg("pet.registrationTooLarge"))
            file = QSaveFile(str(path))
            if not file.open(QIODevice.WriteOnly) or file.write(data) != len(data):
                raise OSError(_msg("pet.registrationSaveFailed"))
            self._verify_registration_sources()
            if not file.commit():
                raise OSError(_msg("pet.registrationSaveFailed"))
            self._error = ""
        except (ValueError, OSError) as error:
            self._error = _display_failure(error, "pet.registrationSaveFailed")
        self.settingsChanged.emit()

    @Slot()
    def loadRegistration(self):
        self._registration_dialog(save=False)

    def load_registration_from(self, path, *, expected=None):
        try:
            revision = _file_revision(path)
            with open(path, "rb") as stream:
                data = stream.read(_REGISTRATION_LIMIT + 1)
            if len(data) > _REGISTRATION_LIMIT:
                raise ValueError(_msg("pet.registrationTooLarge"))
            document = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_registration_object)
            if expected is None:
                expected = self._document()
            matrix, pivot = load_registration_document(document, expected, allow_legacy=True)
            if document["version"] == 1:
                current = self._registration_guard()
                choice = QMessageBox.question(None, _msg("text.0565"), _msg("pet.registrationLegacy"),
                                              QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if not isValid(self) or self._closed or choice != QMessageBox.Yes:
                    return
                if not current():
                    raise ValueError(_msg("pet.registrationChanged"))
            if _file_revision(path) != revision:
                raise ValueError(_msg("pet.registrationChanged"))
            self._verify_registration_sources()
            self._error = ""
            if not np.array_equal(self.matrix, matrix) or not np.array_equal(self.pivot, pivot):
                self.pivot = pivot
                self.set_registration(matrix)
        except OSError:
            self._error = _msg("pet.registrationReadFailed")
        except (OverflowError, RecursionError):
            self._error = _msg("text.0021")
        except (ValueError, TypeError, AttributeError) as error:
            self._error = _display_failure(error, "pet.registrationInvalid", registration_fields=expected or ())
        self.settingsChanged.emit()

    def full_reset_scope(self):
        return self._full_reset_scope(tuple(self._viewport_dict.values()), "reset.petLayout", True)

    def _handle_tool_command(self, command):
        if command == "viewport:reset":
            self._reset_palettes()
            self._target_mpr_state = self._initial_mpr_state
            self._ct_inverted = False
            if self._last_result and self._last_result.ct_volume:
                self._ct_window = self._last_result.ct_volume.default_window
            self.settingsChanged.emit()
            self.pet_display.reset()
            for v in self._viewport_dict.values():
                v.reset_all_view_state(reset_slice=False)
            self.request_render()

    def _handle_tool_reset_requested(self, value):
        if value == "registration":
            self.resetRegistration()
        elif value == "ct-window":
            self._ct_inverted = False
            if self._last_result:
                self.set_ct_window(self._last_result.ct_volume.default_window)
        elif value == "pet-window":
            self.pet_display.reset()
        elif value == "viewport-settings":
            self.setCompactCrosshair(True)
            self.setCompactOverlay(True)
            self.activeViewport.reset_tool_state(ToolType.VIEWPORT_SETTINGS)
        elif value == "window":
            self.pet_display.reset()
        elif value == "pseudocolor":
            self._reset_palettes()
            self.settingsChanged.emit()
            self.request_render()
        elif value == "fusion-blend":
            self.setOpacity(0.5)
        elif value == "mpr-rotate-3d":
            self._target_mpr_state = self._initial_mpr_state
            self.request_render()
        elif self.activeViewport:
            self.activeViewport.reset_tool_state(ToolType(value))

    def dispose(self):
        self._closed = True
        self._registration_file = None
        self._clear_locator_context()
        self.sourceClosed.emit()
        self._refine_timer.stop()
        self._locator_timer.stop()
        super().dispose()
