"""Snapshot current-tab measurements and masks, then export off the GUI thread."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
import numpy as np

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot
from shiboken6 import isValid
from voxplane.i18n import message as _msg
from voxplane.i18n.messages import error_message
from voxplane.i18n.qt import translated_property as _TextProperty
from voxplane.i18n.widgets import QFileDialog
from voxplane.ui.file_location import completed_path, reveal_path
from .tab.analysis_source import analysis_source, same_source


def _can_import_in_mpr(series):
    from voxplane.core.ct import ct_view_error
    from voxplane.core.mr import mr_view_error
    from voxplane.core.pet import validate_pet_2d_series
    from voxplane.core.volume_manager import VolumeManager, VolumeBuildError
    if not series or ct_view_error(series, "mpr") or mr_view_error(series, "mpr"):
        return False
    try:
        validate_pet_2d_series(series)
        VolumeManager.validate_reconstruction_grid(series)
    except (ValueError, VolumeBuildError):
        return False
    return True


def _instances(catalog, uid, phase=None, sop=None):
    series = catalog.get_series(uid)
    if series is None:
        raise ValueError(_msg("results.invalidSource"))
    if phase is not None:
        selected = series.phase_by_identifier(phase)
        if selected is None:
            raise ValueError(_msg("results.changedSource"))
        return tuple(selected.instances)
    if sop:
        phases = [
            p
            for p in series.phases
            if any(i.sop_instance_uid == sop for i in p.instances)
        ]
        if len(phases) == 1:
            return tuple(phases[0].instances)
    return tuple(series.instances)


def _source_phase_identifier(tab, phase_index):
    """VOI/workspace phases are indexes; catalog phases use DICOM identifiers."""
    if phase_index is None:
        return None
    identifiers = tab._phase_identifiers
    if not isinstance(phase_index, int) or not 0 <= phase_index < len(identifiers):
        raise ValueError(_msg("results.changedSource"))
    return identifiers[phase_index]


def export_segment_records(voi, *, include_voi=False, series_uid=None, freeze=True):
    """Snapshot exportable records from the current phase and selected analysis run."""
    from voxplane.core.mpr_voi import VoiEvaluation

    if voi._draft:
        raise ValueError(_msg("text.0390"))
    for record in voi.current_records:
        if not include_voi and record["kind"] != "segmentation":
            continue
        if series_uid is not None and record["series"] != series_uid:
            continue
        volume = voi.sources.get(record["series"])
        if record.get("analysis_run_id") and not voi.in_displayed_run(record, volume):
            continue
        evaluation = voi.evaluations.get(record["id"])
        invalid = _msg("results.invalidSegment", name=record["name"])
        if (not isinstance(evaluation, VoiEvaluation) or volume is None
                or evaluation.geometry != volume.geometry or not isinstance(evaluation.metrics, dict)):
            raise ValueError(invalid)
        mask, offset = evaluation.mask, evaluation.offset
        bounds = volume.modality_pixels.shape
        if (not isinstance(mask, np.ndarray) or mask.dtype != bool or mask.ndim != 3 or not mask.size
                or not isinstance(offset, np.ndarray) or offset.shape != (3,)
                or offset.dtype.kind not in "iu" or np.any(offset < 0) or np.any(offset > bounds)
                or np.any(np.asarray(bounds) - offset < mask.shape)):
            raise ValueError(invalid)
        if not mask.any():
            if record.get("mask_origin") == "candidate_draft" and record.get("nodule_candidate"):
                continue
            raise ValueError(_msg("results.emptySegment", name=record["name"]))
        if include_voi and not {"volume", "mean", "sd", "minimum", "maximum", "count"} <= evaluation.metrics.keys():
            raise ValueError(invalid)
        if freeze:
            evaluation = replace(evaluation, mask=mask.copy(), offset=offset.copy(),
                                 metrics=dict(evaluation.metrics))
        yield dict(record), evaluation


def _segment_revision(record, evaluation):
    """Track the exported data, including edits made in place during a dialog."""
    from hashlib import sha256
    from voxplane.core.workspace_state import fingerprint
    # Records may reference the same mask as the evaluation. Hash it only once,
    # without applying the size limit for storing a portable workspace.
    metadata = {k: v for k, v in record.items() if k != "mask"}
    mask = evaluation.mask
    return (fingerprint((metadata, evaluation.offset, evaluation.metrics,
                         evaluation.geometry.voxel_to_patient, evaluation.threshold,
                         evaluation.value_range, mask.shape)), sha256(np.packbits(mask)).digest())


def _dicom_revision(planar, segments):
    from voxplane.core.workspace_state import fingerprint
    return (tuple(fingerprint((r.measurement, r.frame, r.is_mpr)) for r in planar),
            tuple(_segment_revision(r.record, r.evaluation) for r in segments))


def capture_dicom_results(workspace, catalog, *, report=True, freeze=True):
    tab = workspace.activeTab
    if tab is None:
        raise ValueError(_msg("results.noResults"))
    from voxplane.core.dicom_results import PlanarResult, SegmentResult

    planar, segments = [], []
    if report:
        for view in tab.viewports_by_id.values():
            measure = getattr(view, "_measure_controller", None)
            if measure is None:
                continue
            if measure.has_active_transaction:
                raise ValueError(_msg("text.0383"))
            measurements = [
                item
                for item in measure.committed_measurements
                if str(getattr(item, "kind", "")) != "arrow"
            ]
            owner = getattr(view, "owner", None)
            if (
                measurements
                and getattr(owner, "isFusion", False)
                and getattr(view, "viewportRole", "") in ("pet", "fusion")
                and not np.allclose(owner.matrix, np.eye(4))
            ):
                raise ValueError(_msg("results.geometryMismatch"))
            settings = getattr(
                getattr(view, "_tool_controller", None), "mpr_projection_settings", None
            )
            if measurements and (
                (settings is not None and settings.enabled)
                or getattr(view, "viewportRole", "") == "mip"
            ):
                raise ValueError(_msg("results.projectedMeasurement"))
            for item in measurements:
                frame = measure.frame_for(item.measurement_id)
                instances = _instances(catalog, item.series_uid, sop=item.sop_instance_uid)
                if getattr(view, "viewportType", "") == "stack":
                    from voxplane.application.view_capabilities import permits_measurement_result
                    if (not 0 <= item.slice_index < len(instances)
                            or not permits_measurement_result(instances[item.slice_index])):
                        raise ValueError(_msg("results.missingPlane"))
                if frame is not None and len(frame) == 7:
                    context = frame[6]
                    if isinstance(context, (tuple, list)) and len(context) == 2 and context[0] == "phase":
                        phase = context[1]
                        if not isinstance(phase, int):
                            raise ValueError(_msg("results.changedSource"))
                        # Only discard a phase marker after resolving its exact
                        # DICOM sources; current tab phase can differ from the
                        # phase on which this committed measurement was drawn.
                        instances = _instances(catalog, item.series_uid, phase=phase)
                        frame = frame[:6]
                planar.append(
                    PlanarResult(
                        item,
                        frame,
                        instances,
                        is_mpr=getattr(view, "_plane_geometry", None) is not None,
                    )
                )
    voi = getattr(tab, "_voi_controller", None)
    if voi is not None:
        for record, frozen in export_segment_records(voi, include_voi=report, freeze=freeze):
            segments.append(
                SegmentResult(
                    dict(record),
                    frozen,
                    _instances(
                        catalog,
                        record["series"],
                        _source_phase_identifier(tab, record.get("phase")),
                    ),
                )
            )
    if not planar and not segments:
        raise ValueError(_msg("results.noResults"))
    return tuple(planar), tuple(segments)


class DicomResultsController(QObject):
    changed = Signal()
    _i18n_message = Signal()
    importTargetChanged = Signal()
    completed = Signal(object, bool, str)
    masksCompleted = Signal(object)
    documentCompleted = Signal(object)

    def __init__(self, workspace, catalog, parent=None):
        super().__init__(parent)
        self.workspace, self.catalog = workspace, catalog
        self._busy = self._error = self._closed = False
        self._message = self._result_path = self._operation = ""
        self._cancel = Event()
        self._pending_import = None
        self._checked_import_series = None
        self._import_in_mpr = False
        self._check_import = QTimer(self)
        self._check_import.setSingleShot(True)
        self._check_import.timeout.connect(self._finish_mpr_jump)
        if hasattr(workspace, "activeViewportChanged"):
            workspace.activeViewportChanged.connect(self.importTargetChanged)
            workspace.activeTabChanged.connect(self._import_tab_changed)
            workspace.loadingStatesChanged.connect(self._queue_mpr_check)
            if hasattr(workspace, "registry"):
                workspace.registry.activeTabChanged.connect(self._import_tab_changed)
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="dicom-results"
        )
        self.completed.connect(self._finish)
        self.masksCompleted.connect(self._accept_masks)
        self.documentCompleted.connect(self._accept_document)

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property(bool, notify=changed)
    def isError(self):
        return self._error

    @_TextProperty(
        str, notify=_i18n_message, notify_name="_i18n_message", source_notify="changed"
    )
    def message(self):
        return self._message

    @Property(str, notify=changed)
    def operation(self):
        return self._operation

    @Property(str, notify=changed)
    def resultPath(self):
        return self._result_path

    @Slot(result=bool)
    def openResultLocation(self):
        return reveal_path(self._result_path)

    @Slot()
    def cancel(self):
        self._pending_import = None
        self._cancel.set()

    @Slot(str)
    def exportResults(self, kind):
        if self._busy or self._closed:
            return
        # Validate before showing a destination chooser.
        self._operation = "export"
        try:
            tab = self.workspace.activeTab
            planar, segments = capture_dicom_results(
                self.workspace, self.catalog, report=kind == "sr", freeze=False)
            unchanged = self.catalog.source_check(
                {p.measurement.series_uid for p in planar} | {s.record["series"] for s in segments})
            revision = _dicom_revision(planar, segments)
        except (ValueError, MemoryError) as error:
            self._finish(error_message(error), True, "")
            return
        path = QFileDialog.getExistingDirectory(None, _msg("results.chooseDirectory"))
        if not path or not isValid(self) or self._closed or self._busy:
            return
        if tab is not self.workspace.activeTab or not unchanged():
            self._finish(_msg("inventory.changed"), True, "")
            return
        self.export_to(path, kind=kind, revision=revision)

    def export_to(self, path, *, kind="sr", revision=None):
        if self._busy or self._closed:
            return False
        self._operation = "export"
        try:
            if kind not in ("seg", "sr"):
                raise ValueError(_msg("text.0397"))
            planar, segments = capture_dicom_results(
                self.workspace, self.catalog, report=kind == "sr"
            )
            if revision is not None and _dicom_revision(planar, segments) != revision:
                raise ValueError(_msg("inventory.changed"))
        except (ValueError, MemoryError) as error:
            self._finish(error_message(error), True, "")
            return False
        self._cancel.clear()
        self._busy, self._error, self._message, self._result_path = (
            True,
            False,
            _msg("results.writing"),
            "",
        )
        self.changed.emit()

        def write():
            from voxplane.core.dicom_results import write_results

            return write_results(
                path,
                planar,
                segments,
                report=kind == "sr",
                cancelled=self._cancel.is_set,
            )

        def done(future):
            try:
                output, count = future.result()
                message = _msg("results.written", count=count)
                if planar:
                    message += "\n" + _msg("results.slicerHint")
                error, path = False, completed_path(output)
            except InterruptedError:
                message, error, path = _msg("results.cancelled"), False, ""
            except Exception as exc:
                message, error, path = (
                    _msg("results.failed", reason=error_message(exc)),
                    True,
                    "",
                )
            if not self._closed:
                self.completed.emit(message, error, path)

        self._executor.submit(write).add_done_callback(done)
        return True

    def _mask_target(self, *, exporting=False):
        tab = self.workspace.activeTab
        voi = getattr(tab, '_voi_controller', None)
        if voi is not None and (voi._draft or (not exporting and voi.busy)):
            raise ValueError(_msg("text.0390"))
        source = analysis_source(tab)
        if source is None:
            raise ValueError(_msg("seg.openMpr"))
        voi, volume = source
        view = tab.activeViewport
        if tab.toolController.mpr_projection_settings.enabled:
            raise ValueError(_msg("results.projectedMeasurement"))
        instances = _instances(
            self.catalog, volume.series_uid, _source_phase_identifier(tab, voi._phase)
        )
        return tab, voi, view, volume, instances

    @Property(str, notify=importTargetChanged)
    def importMode(self):
        if getattr(self.workspace, "activeTabType", "") != "2d":
            return "direct"
        view = self.workspace.activeViewport
        series = self.catalog.get_series(view.viewport_config.series_uid) if view else None
        # Catalog updates replace immutable records. Several QML bindings may ask
        # about the same stack while the panel opens or selection changes.
        if series is not self._checked_import_series:
            self._checked_import_series = series
            self._import_in_mpr = _can_import_in_mpr(series)
        return "mpr" if self._import_in_mpr else "unavailable"

    @Slot()
    def _import_tab_changed(self):
        registry = getattr(self.workspace, "registry", self.workspace)
        if self._pending_import is not None:
            tab, _ = self._pending_import
            if tab is not registry.activeTab or tab is not self.workspace.activeTab:
                self._pending_import = None
        self.importTargetChanged.emit()

    @Slot()
    def _queue_mpr_check(self):
        if self._pending_import is not None:
            self._check_import.start(0)

    @Slot()
    def _finish_mpr_jump(self):
        if self._closed or self._pending_import is None:
            return
        tab, series = self._pending_import
        if self.workspace.activeTab is not tab or self.catalog.get_series(series.series_instance_uid) is not series:
            self._pending_import = None
            return
        state = self.workspace.activeLoadState
        if state is not None and state.loading:
            return
        self._pending_import = None
        if state is not None and state.status == "ready":
            self.importSegmentation()

    @Slot()
    def importDocument(self):
        import weakref
        from voxplane.core.document_review import read_document
        if self._busy or self._closed or self.workspace.activeTabType != "2d":
            return
        view = self.workspace.activeViewport
        if not getattr(view, "reviewDocument", None) or view.loadState != "ready":
            return
        series = self.catalog.get_series(view.viewport_config.series_uid)
        if not series:
            return
        path, _ = QFileDialog.getOpenFileName(
            None, _msg("review.open"), "", "DICOM (*.dcm *.DCM *.sr *.pr);;All files (*)"
        )
        if not path or self._closed or self._busy or self.workspace.activeViewport is not view:
            return
        target = weakref.ref(view)
        catalog = self.catalog.snapshot()
        self._cancel.clear()
        self._operation = "import"
        self._busy, self._error, self._message, self._result_path = True, False, _msg("review.reading"), ""
        self.changed.emit()

        def read():
            # An image reference is ambiguous even if the other UID owner
            # ended up in a different series in the same catalog.
            others = {i.sop_instance_uid for s in catalog.values() if s is not series for i in s.instances}
            return read_document(path, series, ambiguous=others, cancelled=self._cancel.is_set)

        def done(future):
            try:
                payload = (target, series, catalog, future.result(), None)
            except Exception as exc:
                payload = (target, series, catalog, (), exc)
            if not self._closed:
                self.documentCompleted.emit(payload)

        self._executor.submit(read).add_done_callback(done)

    @Slot(object)
    def _accept_document(self, payload):
        from voxplane.core.document_review import DocumentReviewError
        if self._closed:
            return
        target, series, catalog, items, error = payload
        view = target()
        if self._cancel.is_set() or isinstance(error, InterruptedError):
            self._finish(_msg("results.cancelled"), False, "")
        elif (view is None or self.workspace.activeTabType != "2d" or self.workspace.activeViewport is not view
              or self.catalog.get_series(series.series_instance_uid) is not series
              or any(catalog.get(k) is not v for k, v in self.catalog.snapshot().items())):
            self._finish(_msg("results.changedSource"), True, "")
        elif error is not None:
            self._finish(error_message(error) if isinstance(error, DocumentReviewError)
                         else _msg("review.unsupported"), True, "")
        else:
            view.reviewDocument.open(items)
            self._finish("", False, "")

    @Slot()
    def importSegmentation(self):
        if self._busy or self._closed:
            return
        self._operation = "import"
        if getattr(self.workspace, "activeTabType", "") == "2d":
            if self.importMode != "mpr":
                self._finish(_msg("seg.openMpr"), True, "")
                return
            series = self._checked_import_series
            uid = series.series_instance_uid
            self.workspace.activeWorkspace(uid, "mpr")
            registry = getattr(self.workspace, "registry", self.workspace)
            tab = registry.activeTab
            if (tab and tab.tab_config.tab_type.value == "mpr"
                    and tab.tab_config.series_metas[0].series_uid == uid):
                owner = self.workspace
                if hasattr(owner, "manager"):
                    owner = owner.manager.owner(tab.tab_config.tab_id)
                destination = self if owner is self.workspace else owner.exportController.dicomResults
                if not destination.busy:
                    destination._pending_import = (tab, series)
                    tab.activeToolController.activateTool("import")
                    destination._queue_mpr_check()
            return
        self._pending_import = None
        try:
            target, voi, _, volume, _ = self._mask_target()
            phase = voi._phase
        except ValueError as error:
            self._finish(error_message(error), True, "")
            return
        path, _ = QFileDialog.getOpenFileName(
            None, _msg("seg.chooseFile"), "", "Segmentation (*.dcm *.DCM *.nrrd *.nhdr);;All files (*)"
        )
        if path and self.workspace.activeTab is target and voi._phase == phase:
            current = analysis_source(target)
            if current and same_source(volume, current[1]):
                self.import_from(path)

    def import_from(self, path):
        if self._busy or self._closed:
            return False
        self._operation = "import"
        try:
            tab, voi, view, volume, instances = self._mask_target()
        except ValueError as error:
            self._finish(error_message(error), True, "")
            return False
        from voxplane.core.segmentation_import import read_segmentation

        if str(path).lower().endswith((".nrrd", ".nhdr")):
            from voxplane.core.nrrd_exchange import read_segmentation as read_nrrd_segmentation
            phase = voi._phase
            return self._start_masks(voi, volume, phase,
                lambda: read_nrrd_segmentation(path, volume, phase=phase, cancelled=self._cancel.is_set))

        phase = voi._phase
        return self._start_masks(
            voi,
            volume,
            phase,
            lambda: read_segmentation(
                path, volume, instances, phase=phase, cancelled=self._cancel.is_set
            ),
        )

    @Slot()
    def exportNrrd(self):
        self.export_nrrd_to()

    def export_nrrd_to(self, path=None):
        """Export the current phase's source and selected-run segments."""
        if self._busy or self._closed:
            return False
        self._operation = "export"
        try:
            tab, voi, _, volume, _ = self._mask_target(exporting=True)
            revision = None
            if path is None:
                unchanged = self.catalog.source_check([volume.series_uid])
                phase = voi._phase
                current_masks = export_segment_records(voi, series_uid=volume.series_uid, freeze=False)
                revision = tuple(_segment_revision(*pair) for pair in current_masks)
                path = QFileDialog.getExistingDirectory(None, _msg("results.chooseDirectory"))
                if not path or not isValid(self) or self._closed or self._busy:
                    return False
                if not unchanged() or tab is not self.workspace.activeTab:
                    raise ValueError(_msg("inventory.changed"))
                _, current, _, source, _ = self._mask_target(exporting=True)
                if current is not voi or current._phase != phase or source is not volume:
                    raise ValueError(_msg("inventory.changed"))
            selected = list(export_segment_records(voi, series_uid=volume.series_uid))
            if revision is not None and tuple(_segment_revision(*pair) for pair in selected) != revision:
                raise ValueError(_msg("inventory.changed"))
            records = [record for record, _ in selected]
            evaluations = {record["id"]: result for record, result in selected}
            # Scalar pixels and evaluations are immutable during rendering;
            # keep the volume reference alive until the worker completes.
        except (KeyError, ValueError, MemoryError) as error:
            self._finish(error_message(error), True, "")
            return False
        self._cancel.clear()
        self._busy, self._error, self._message, self._result_path = True, False, _msg("results.writing"), ""
        self.changed.emit()

        def write():
            from pathlib import Path
            import shutil
            import tempfile
            from uuid import uuid4
            from voxplane.core.nrrd_exchange import write_nrrd, write_segmentation
            root = Path(path)
            staging = Path(tempfile.mkdtemp(prefix=".nrrd-", dir=root))
            try:
                write_nrrd(staging / "source.nrrd", volume.modality_pixels,
                    volume.geometry.voxel_to_patient,
                    metadata={"VoxPlane_SourceSeriesUID": volume.series_uid, "VoxPlane_Unit": volume.pixel_value_meta.unit or "Source"},
                    cancelled=self._cancel.is_set)
                if records:
                    write_segmentation(staging / "segmentation.seg.nrrd", volume, records, evaluations, cancelled=self._cancel.is_set)
                if self._cancel.is_set():
                    raise InterruptedError()
                target = root / ("VoxPlane-NRRD-" + uuid4().hex[:8])
                staging.rename(target)
                return str(target), 2 if records else 1
            finally:
                if staging.exists():
                    shutil.rmtree(staging)

        def done(future):
            try:
                target, count = future.result()
                payload = (_msg("nrrd.written", count=count), False, target)
            except InterruptedError:
                payload = (_msg("results.cancelled"), False, "")
            except Exception as error:
                payload = (_msg("results.failed", reason=error_message(error)), True, "")
            if not self._closed:
                self.completed.emit(*payload)
        self._executor.submit(write).add_done_callback(done)
        return True

    @Slot(result=bool)
    @Slot(str, result=bool)
    def convertSelectedRoi(self, expected_key: str = ""):
        if self._busy or self._closed:
            return False
        self._operation = "convert"
        try:
            tab, voi, view, volume, instances = self._mask_target()
            if not same_source(getattr(view, '_voi_volume', None), volume):
                raise ValueError(_msg("seg.roiRequired"))
            measure = view._measure_controller
            item = measure.selected_committed_measurement
            if (
                item is None
                or (expected_key and expected_key != view.viewportId + ":" + item.measurement_id)
                or str(getattr(item, "kind", "")) != "freehand"
            ):
                raise ValueError(_msg("seg.roiRequired"))
            frame = measure.frame_for(item.measurement_id)
        except ValueError as error:
            self._finish(error_message(error), True, "")
            return False
        from voxplane.core.segmentation_masks import roi_to_mask

        phase = voi._phase
        source_phase_identifier = _source_phase_identifier(tab, phase)

        def convert():
            record, evaluation = roi_to_mask(volume, item, frame, phase=phase,
                                            source_phase_identifier=source_phase_identifier)
            return [record], {record["id"]: evaluation}

        return self._start_masks(voi, volume, phase, convert)

    def _start_masks(self, voi, volume, phase, action):
        import weakref

        target = weakref.ref(voi)
        self._cancel.clear()
        self._busy, self._error, self._message, self._result_path = (
            True,
            False,
            _msg("seg.reading"),
            "",
        )
        self.changed.emit()

        def done(future):
            try:
                records, evaluations = future.result()
                payload = (target, volume, phase, records, evaluations, None)
            except Exception as error:
                payload = (target, volume, phase, [], {}, error)
            if not self._closed:
                self.masksCompleted.emit(payload)

        self._executor.submit(action).add_done_callback(done)
        return True

    @Slot(object)
    def _accept_masks(self, payload):
        if self._closed:
            return
        target, volume, phase, records, evaluations, error = payload
        try:
            if self._cancel.is_set() or isinstance(error, InterruptedError):
                raise InterruptedError()
            if error is not None:
                raise error
            voi = target()
            if (
                voi is None
                or voi._closed
                or voi._phase != phase
                or not voi._phase_ready
                or voi._draft
                or not same_source(voi.sources.get(volume.series_uid), volume)
            ):
                raise ValueError(_msg("seg.targetChanged"))
            # Reject a result that could not survive undo/save before mutating
            # the live scene. Masks stay embedded; the SEG file may be moved.
            from voxplane.core.workspace_state import dumps, MAX_MASK_VOXELS

            combined = [*voi.records, *records]
            if sum(r["mask"].size for r in combined if "mask" in r) > MAX_MASK_VOXELS:
                raise ValueError(_msg("seg.tooLarge"))
            dumps({"voi": combined})
            voi.add_masks(records, evaluations)
            self._finish(_msg("seg.loaded", count=len(records)), False, "")
        except InterruptedError:
            self._finish(_msg("results.cancelled"), False, "")
        except Exception as exc:
            self._finish(_msg("seg.failed", reason=error_message(exc)), True, "")

    @Slot(object, bool, str)
    def _finish(self, message, error, path):
        self._busy, self._message, self._error, self._result_path = (
            False,
            message,
            error,
            path,
        )
        self.changed.emit()

    def shutdown(self):
        self._closed = True
        self._pending_import = None
        self._check_import.stop()
        self._cancel.set()
        self._executor.shutdown(wait=True, cancel_futures=True)
