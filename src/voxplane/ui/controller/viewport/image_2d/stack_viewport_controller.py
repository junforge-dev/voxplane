import logging
import uuid
from dataclasses import replace
from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtGui import QGuiApplication

from voxplane.i18n import message
from voxplane.i18n.qt import translated_property
from voxplane.model import (
    RenderRequest,
    RenderResult,
    StackRenderRequest,
    StackRenderResult,
    TwoDViewType,
    ViewportConfig,
    WindowLevel,
)
from voxplane.ui.controller.tab.tool_controller import ToolController
from voxplane.ui.controller.viewport.controller.document_review_controller import DocumentReviewController
from voxplane.ui.controller.viewport.controller.mtf_controller import MtfController
from voxplane.ui.controller.viewport.controller.fwhm_controller import FwhmController
from voxplane.ui.controller.viewport.controller.water_qa_controller import WaterQaController
from .image_2d_viewport_controller import (
    Image2DViewportController,
)

logger = logging.getLogger(__name__)
class StackViewportController(Image2DViewportController):
    exportReadinessChanged = Signal()
    _i18n_pendingSliceText = Signal()

    def __init__(
        self,
        viewport_config: ViewportConfig,
        tool_controller: ToolController,
        parent=None,
    ) -> None:
        if viewport_config.viewport_type != TwoDViewType.STACK:
            raise ValueError(
                "StackViewportController requires a stack viewport config"
            )
        super().__init__(viewport_config, tool_controller, parent)
        self.cine_window = None
        self.imageSourceChanged.connect(self.exportReadinessChanged)
        self.renderRequested.connect(self._export_pending)
        self._review_document = DocumentReviewController(self)
        self._mtf_controller = MtfController(self)
        self._fwhm_controller = FwhmController(self)
        self._qa_controller = WaterQaController(
            viewport_config.series_meta.modality, self,
            supports_ct_analysis=viewport_config.series_meta.supports_ct_analysis)
        for signal in (self._mtf_controller.roiController.measurementsChanged,
                       self._fwhm_controller.roiController.measurementsChanged,
                       self._qa_controller.stateChanged):
            signal.connect(self._capture_overlay_changed)
        for signal in (self.renderRequested, self.loadStateChanged, self.imageDimensionChanged,
                       self.activeInteractionChanged, self._measure_controller.activeTransactionChanged,
                       self._mtf_controller.roiController.activeTransactionChanged,
                       self._fwhm_controller.roiController.activeTransactionChanged,
                       self._qa_controller.stateChanged, self._text_annotation_controller.annotationsChanged):
            signal.connect(self.roiPasteStateChanged)
        if isinstance(QGuiApplication.instance(), QGuiApplication):
            QGuiApplication.clipboard().dataChanged.connect(self.roiPasteStateChanged)
        owner = self.workspaceTab
        if owner is not None:
            for service in (self._mtf_controller, self._fwhm_controller, self._qa_controller):
                service.recordsChanged.connect(owner.persistenceChanged.emit)
        tool_controller.serviceSelected.connect(self._service_selected)
        tool_controller.activePanelChanged.connect(self._service_panel_changed)
        self.transformChanged.connect(self._mtf_controller.roiController.clearHover)
        self.transformChanged.connect(self._fwhm_controller.roiController.clearHover)

    @Property(QObject, constant=True)
    def reviewDocument(self):
        return self._review_document

    @Slot(str)
    def _service_selected(self, action):
        if action == "service:qa":
            self._qa_controller.activate()

    @Slot()
    def _service_panel_changed(self):
        if self._tool_controller.restoring_selection:
            return
        if self._tool_controller.activePanel == "service" and self._tool_controller.activeService == "service:qa":
            self._qa_controller.activate()

    @Slot(QObject)
    def attachCineWindow(self, window):
        self.cine_window = window

    @Slot(object)
    def _export_pending(self, request):
        self.exportReadinessChanged.emit()

    @Property(bool, notify=exportReadinessChanged)
    def exportReady(self):
        return not self.render_pending and not getattr(self.workspaceTab, "playing", False)

    @translated_property(str, notify=_i18n_pendingSliceText, notify_name="_i18n_pendingSliceText",
                         source_notify="exportReadinessChanged")
    def pendingSliceText(self):
        frame = self._frame_meta
        if (not self.render_pending or self.loadState != "ready" or frame is None
                or self.sliceIndex == frame.slice_index):
            return ""
        return message("slice.pending", current=frame.slice_index + 1, target=self.sliceIndex + 1)

    def cine_request(self, index):
        request = replace(self._build_render_request(initial=False), slice_index=index)
        self._latest_request_id = request.request_id
        self.render_pending = True
        return request

    def cancel_cine_request(self, pending):
        if pending and pending == self._latest_request_id:
            self._latest_request_id = str(uuid.uuid4())
            self.render_pending = False

    def _pause_cine(self):
        owner = self.workspaceTab
        if owner and getattr(getattr(owner, "cine", None), "view", None) is self:
            owner.pausePlayback()

    def refresh_stack(self, meta, change):
        """Refresh geometry, results and the visible slice as one catalog update."""
        index = self._state.slice_index
        previous_ct = self.supportsCtWindow
        self.viewport_config = replace(self.viewport_config, series_meta=meta)
        self._cursor_controller.viewport_config = self.viewport_config
        if previous_ct != self.supportsCtWindow:
            self._qa_controller.set_available(self.supportsCtWindow)
            self.windowPresetsChanged.emit()
        if index is not None and 0 <= index < len(change.old) and change.can_keep_source(change.old[index]):
            self.overlayChanged.emit()
            return
        self._pause_cine()
        self._last_good_slice = change.positions.get(self._last_good_slice)
        if index is None:
            self.request_first_loader()
            return
        self._baseline_slice_index = change.positions.get(self._baseline_slice_index, self._baseline_slice_index)
        if change.moved:
            self.cancelMeasurement()
            self._text_annotation_controller.cancelDraft()
            state = self._measure_controller.persistent_state()
            if change.measurements(state):
                self._measure_controller.restore_state(state)
            annotations = self._text_annotation_controller
            annotations._annotations = change.annotations(annotations._annotations)
            annotations.annotationsChanged.emit()
            self._qa_controller.reindex_stack(change)
            for controller in (self._mtf_controller, self._fwhm_controller):
                state = controller.persistent_state()
                if change.analysis(state):
                    controller.restore_state(state)
        target = change.positions.get(index, min(index, change.count - 1))
        self._state = replace(self._state, slice_index=target, slice_count=change.count)
        self.sliceChanged.emit()
        self.request_render()

    def _initial_slice_index(self) -> int:
        meta = self.viewport_config.series_meta
        if meta.presentation_only and hasattr(meta, "clip_index"):
            return meta.clip_index.initial
        return max(0, meta.slice_count // 2) if meta.modality.upper() == "MR" else 0

    def _prepare_slice_index_change(self, index: int, *, reposition: bool = False) -> bool:
        domains = getattr(self.viewport_config.series_meta, "window_domains", ())
        previous = self.viewport_state.slice_index
        if (domains and previous is not None and 0 <= previous < len(domains)
                and 0 <= index < len(domains) and domains[index] != domains[previous]):
            # A saved range can have the same label on incompatible scales.
            from voxplane.model.display_mapping import DisplayMappingIntent

            self.prefer_voi_lut = self._baseline_prefer_voi_lut = True
            self._baseline_window = None
            self._window_level_operation.cancel()
            self._state = replace(self._state, window=None, display_mapping=DisplayMappingIntent())
        return super()._prepare_slice_index_change(index, reposition=reposition)

    def apply_slice_index(self, index: int) -> None:
        self._pause_cine()
        meta = self.viewport_config.series_meta
        clips = getattr(meta, "clip_index", None)
        previous = clips.at(self.sliceIndex) if clips else None
        new_source = meta.presentation_only and (not previous or previous is not clips.at(index))
        if not self._prepare_slice_index_change(index):
            return
        if new_source:
            # Two clips can differ in bit depth, VOI and even color type.
            self.prefer_voi_lut = True
            self._state = replace(self._state, window=None, inverted=False)
        self.request_render()

    def request_render(self, *, window_only: bool = False) -> None:
        if self.loadState == "error":
            # A second source check can fail with the very same message.
            # Retire the previous action immediately, even in that case.
            self._set_load_state("loading")
        super().request_render(window_only=window_only)

    def navigate_to_slice(
        self,
        index: int,
        window: WindowLevel,
        inverted: bool,
        *,
        prefer_voi_lut: bool = False,
    ) -> None:
        """Atomically select a stack slice and display window."""
        count = self.viewport_state.slice_count
        index = max(0, int(index))
        if count is not None and count > 0:
            index = min(index, count - 1)

        slice_changed = self._prepare_slice_index_change(index)
        # The target file determines the legal width. The current frame
        # may use LINEAR even if the selected frame uses LINEAR_EXACT.
        normalized_window = WindowLevel(center=float(window.center), width=float(window.width))
        window_changed = (
            normalized_window != self.viewport_state.window
            or bool(inverted) != self.viewport_state.inverted
            or self.prefer_voi_lut != prefer_voi_lut
        )
        if window_changed:
            self.prefer_voi_lut = prefer_voi_lut
            self._state = replace(
                self._state,
                window=normalized_window,
                inverted=bool(inverted),
            )
            self.overlayChanged.emit()
        if slice_changed or window_changed or self.loadState == "error":
            self.request_render()


    def _build_render_request(self, *, initial: bool) -> RenderRequest:
        state = self.viewport_state
        return StackRenderRequest(
            request_id=str(uuid.uuid4()),
            viewport_id=self.viewport_config.viewport_id,
            series_uid=self.viewport_config.series_uid,
            slice_index=(
                self._initial_slice_index()
                if initial or state.slice_index is None
                else state.slice_index
            ),
            window=(state.window if initial else self._pet_display.request_window
                    if self.isPetViewport and self._pet_display.target else state.window),
            inverted=False if initial else state.inverted,
            prefer_voi_lut=self.prefer_voi_lut,
            color_map=state.display_style.color_map,
            display_mapping=state.display_mapping,
            value_unit=self.pet_active_unit_id or None,
        )

    def _validate_render_result(self, result: RenderResult) -> None:
        if not isinstance(result, StackRenderResult):
            raise TypeError(
                "StackViewportController requires StackRenderResult"
            )
        if result.view_type != TwoDViewType.STACK:
            raise ValueError("Stack render result has an invalid view type")

    def _apply_specific_render_result(self, result: RenderResult) -> None:
        self.displayed_revision = result.source_revision
        meta = self.viewport_config.series_meta
        if meta.presentation_only:
            if result.frame_meta.source_window is not None:
                self._baseline_window = result.frame_meta.source_window
                self._baseline_prefer_voi_lut = True
            # The series-wide intersection is safe while loading. Once a
            # frame is committed, use the same validated scale as its ruler.
            color = result.frame_meta.pixel_value_meta.quantification == "color"
            calibrated = self.hasPhysicalSpacing
            if color != meta.is_color or calibrated != meta.presentation_calibrated:
                meta = replace(meta, is_color=color, presentation_calibrated=calibrated,
                               color_calibrated=calibrated)
                self.viewport_config = replace(self.viewport_config, series_meta=meta)
                if getattr(self.workspaceTab, "activeViewport", None) is self:
                    self._tool_controller.set_series_capabilities(meta)
        self._last_good_slice = result.frame_meta.slice_index
        if (not self._qa_controller.available
                or result.frame_meta.pixel_value_meta.unit not in ("", "HU")):
            for controller in (self._mtf_controller, self._fwhm_controller, self._qa_controller):
                controller.set_current_slice(result.frame_meta.slice_index)
            return
        self._mtf_controller.set_frame(result.series_uid, result.frame_meta, result.modality_pixel)
        self._fwhm_controller.set_frame(result.series_uid, result.frame_meta, result.modality_pixel)
        self._qa_controller.set_frame(result.series_uid, result.frame_meta, result.modality_pixel,
                                      source_revision=result.source_revision)
