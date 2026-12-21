"""A PET-only volume tab with quantitative display and independent crop state."""
from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property as _TextProperty
import uuid
import numpy as np
from PySide6.QtCore import Property, Signal, Slot
from voxplane.core.pseudocolor import color_map_options
from voxplane.model import ToolType
from voxplane.model.render_models import VolumeLoadRequest
from .controller.pet_display_controller import pet_unit_label
from .palette_volume_controller import PaletteVolumeController


class StandalonePetVolumeController(PaletteVolumeController):
    _i18n_colorMapOptions = Signal()
    _i18n_petUnit = Signal()
    _i18n_petUnitOptions = Signal()

    petDisplayChanged = Signal()

    def __init__(self, config, tools, parent=None):
        super().__init__(config, tools, parent)
        self._unit = None
        self._upper = 1.
        self._threshold_fraction = .1
        self._opacity = .8
        self._init_palette("pet")
        self.paletteChanged.connect(self._display_changed)
        self._initial_unit = None
        self._initial_upper = None
        self._refresh_meta = None
        self._reset_display_pending = False
        self._workspace_upper = None

    def restore_pet_display(self, state):
        self._unit = state["_unit"]
        self._upper = state["_upper"]
        self._threshold_fraction = state["_threshold_fraction"]
        self._opacity = state["_opacity"]
        if self.petUnitId != self._unit:
            if self._unit not in {o["unitId"] for o in self.petUnitOptions}:
                raise ValueError(_msg('text.0558'))
            self._workspace_upper = self._upper
            self._request_volume()
        else:
            self._display_changed()

    @Property(bool, constant=True)
    def isStandalonePetVolume(self): return True

    @Property(float, notify=petDisplayChanged)
    def petUpper(self): return self._upper

    @Property(float, notify=petDisplayChanged)
    def petThreshold(self): return self._threshold_fraction * self._upper

    @Property(float, notify=petDisplayChanged)
    def petOpacity(self): return self._opacity

    @Property(str, notify=petDisplayChanged)
    def petPalette(self): return self._palette

    @_TextProperty(str, notify=_i18n_petUnit, notify_name='_i18n_petUnit', source_notify='petDisplayChanged')
    def petUnit(self): return self.volume.pixel_value_meta.unit if self.volume else ""

    @Property(str, notify=petDisplayChanged)
    def petUnitId(self): return self.volume.pixel_value_meta.unit_id if self.volume else ""

    @_TextProperty('QVariantList', notify=_i18n_petUnitOptions, notify_name='_i18n_petUnitOptions', source_notify='petDisplayChanged')
    def petUnitOptions(self):
        if self.volume is None:
            return []
        meta = self.volume.pixel_value_meta
        return [dict(unitId=o.unit_id, label=pet_unit_label(meta, o)) for o in meta.unit_options if o.available]

    @_TextProperty('QVariantList', notify=_i18n_colorMapOptions, notify_name='_i18n_colorMapOptions')
    def colorMapOptions(self): return color_map_options()

    @Slot()
    def _display_changed(self):
        self.petDisplayChanged.emit()
        self.displayStateChanged.emit()

    @Slot(float)
    def setPetUpper(self, value):
        if not self._disposed and np.isfinite(value) and value > 0:
            self._upper = float(value)
            self._display_changed()

    @Slot(float)
    def setPetThreshold(self, value):
        if not self._disposed and np.isfinite(value) and 0 <= value < self._upper:
            self._threshold_fraction = float(value / self._upper)
            self._display_changed()

    @Slot(float)
    def setPetOpacity(self, value):
        if not self._disposed and np.isfinite(value) and 0 <= value <= 1:
            self._opacity = float(value)
            self._display_changed()

    @Slot(str)
    def setPetUnit(self, value):
        if self._disposed or not self.volume or value == self._unit:
            return
        if value not in {o["unitId"] for o in self.petUnitOptions}:
            return
        self._reset_display_pending = False
        self._unit = value
        self._request_volume()

    def _request_volume(self):
        self._request_id = str(uuid.uuid4())
        self._set_status("loading")
        self.renderRequested.emit(VolumeLoadRequest(request_id=self._request_id,
            viewport_id=self.viewportId, series_uid=self.viewport_config.series_uid,
            value_unit=self._unit))

    def request_render(self):
        if not self._disposed and self.loadState != "loading":
            self._request_volume()

    def refresh_volume(self, meta):
        # Preserve the scale and offset used by the current thresholds without
        # holding a superseded grid through a failed load or repeated rescan.
        if self.volume is not None:
            self._refresh_meta = self.volume.pixel_value_meta
        super().refresh_volume(meta)
        self.petDisplayChanged.emit()

    def handleRenderResult(self, result):
        if not self.accepts_result(result):
            return
        self._request_id = None
        previous_meta = self.volume.pixel_value_meta if self.volume is not None else self._refresh_meta
        self.volume = result.volume
        self._refresh_meta = None
        self._unit = self.volume.pixel_value_meta.unit_id
        if previous_meta is None:
            self._upper = max(.01 if self.volume.pixel_value_meta.is_suv else .001,
                self.volume.default_window.center + self.volume.default_window.width / 2)
            self._initial_unit, self._initial_upper = self._unit, self._upper
        elif not self._reset_display_pending and self._workspace_upper is None:
            current_meta = self.volume.pixel_value_meta
            ratio = current_meta.scale_from_source / previous_meta.scale_from_source
            minimum = .01 if current_meta.is_suv else .001
            if ratio < 0:
                window = self.volume.default_window
                self._upper = max(minimum, window.center + window.width / 2.)
                self._threshold_fraction = .1
            else:
                offset = (getattr(current_meta, "offset_from_source", 0.0)
                          - getattr(previous_meta, "offset_from_source", 0.0) * ratio)
                threshold = self.petThreshold * ratio + offset
                self._upper = max(minimum, self._upper * ratio + offset)
                if offset:
                    self._threshold_fraction = min(max(threshold / self._upper, 0.0), np.nextafter(1., 0.))
        if self._reset_display_pending:
            self._upper = self._initial_upper
            self._reset_display_pending = False
        if self._workspace_upper is not None:
            self._upper, self._workspace_upper = self._workspace_upper, None
        # The voxel grid is unchanged by unit conversion: retain camera and mask.
        self._display_changed()
        self._set_status("ready")

    @Slot()
    def ensureNativeView(self):
        if self._host is not None or self._disposed:
            return
        from voxplane.ui.volume_viewport_host import VolumeViewportHost
        from voxplane.ui.standalone_pet_volume_backend import StandalonePetVolumeBackend
        self._host = VolumeViewportHost(self, lambda widget: StandalonePetVolumeBackend(widget, self))
        self.nativeWindowChanged.emit()
        self._host.sync_status()

    @Slot()
    def resetPetDisplay(self):
        if self._disposed or self._initial_unit is None:
            return
        self._threshold_fraction, self._opacity = .1, .8
        self._reset_palette()
        if self.petUnitId != self._initial_unit or self.loadState == "loading":
            self._reset_display_pending = True
            self._unit = self._initial_unit
            self._request_volume()
        else:
            self._upper = self._initial_upper
        self._display_changed()

    def reset_tool_state(self, tool):
        if tool == ToolType.VOLUME_PRESET:
            self.resetPetDisplay()
        else:
            super().reset_tool_state(tool)

    def reset_all_view_state(self):
        super().reset_all_view_state()
        self.resetPetDisplay()
