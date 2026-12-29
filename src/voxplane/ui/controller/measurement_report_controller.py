"""Capture immutable result rows on the UI thread, write reports in a worker."""
from voxplane.ui.background import submit_job
from voxplane.ui.report_errors import report_error
from voxplane.i18n import message as _msg
from voxplane.i18n.messages import snapshot
from voxplane.i18n.qt import translated_property as _TextProperty
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from dataclasses import replace
from copy import deepcopy
from voxplane.application.measurement_values import measurement_plane
from voxplane.ui.measurement_source import display_parameters, capture_request

from PySide6.QtCore import QObject, Property, Signal, Slot, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPen, QColor, QPolygonF, QFont, QPainterPath
from shiboken6 import isValid

from voxplane.qt_export.measurement_report import csv_bytes, pdf_bytes
from voxplane.qt_export.report_labels import redact_report_labels
from voxplane.core.mtf_quality import actual_method_text
from voxplane.core.ramp_fwhm import ramp_slice_thickness
from voxplane.ui.controller.settings_controller import resolve_settings
from voxplane.core.workspace_state import atomic_write, fingerprint
from voxplane.ui.workspace_results import (
    evaluate_region, matches_report_sampling, reference_slice_label, region_metrics,
    report_frame_details, result_id, study_owner,
)
from voxplane.model.measure import LengthMeasurement, AngleMeasurement, RoiMeasurement
from voxplane.ui.file_location import completed_path, reveal_path
from voxplane.i18n.widgets import QFileDialog

KINDS = {"curve": _msg("measurement.curve"), "freehand": _msg("measurement.freehand"), "length": _msg('text.0321'), "angle": _msg('text.0322'), "rect": _msg('text.0375'), "ellipse": _msg('text.0376'),
         "arrow": _msg('text.0377'), "text": _msg('text.0378'), "voi": "VOI", "segmentation": _msg('text.0379')}


def capture_results(workspace, catalog, *, all_tabs=False, anonymous=True, include_images=False,
                    region_jobs=None, verify_analyses=False, metadata_only=False):
    """Freeze report inputs. Only the export worker opens the referenced images."""
    tabs = ((workspace.all_tabs() if hasattr(workspace, "all_tabs") else list(workspace._tab_dict.values()))
            if all_tabs else [workspace.activeTab])
    rows, pictures, sources = [], [], set()
    picture_groups = {}
    patients, series_names = {}, {}

    def base(uid, view, kind, slice_index=None, frame=None, sop=None, *, view_type=None, source=None):
        series = catalog.get_series(uid)
        if series is None:
            raise ValueError(_msg('text.0380'))
        owner = study_owner(series)
        patient_key = owner[0]
        patient = patients.setdefault(patient_key, _msg('text.0381', value1=len(patients) + 1))
        label = series_names.setdefault(uid, _msg('text.0382', value1=len(series_names) + 1))
        phase = next((i+1 for i, p in enumerate(series.phases)
                      if any(instance.sop_instance_uid == sop for instance in p.instances)), None)
        identifier, pose = report_frame_details(frame, source, view_type=view_type) or (None, ())
        if identifier is not None:
            phase = series.phase_identifiers.index(identifier) + 1 if identifier in series.phase_identifiers else None
        row = dict(_series_uid=uid, _sop_uid=sop, _view_type=view_type, _phase_identifier=identifier,
                   _stack_index=slice_index if view_type == "stack" else None,
                   _study_owner=owner, _patient_key=patient_key, _source=(uid, sop, repr(frame)),
                   patient=patient if anonymous else series.patient_name,
                   patient_id="" if anonymous else series.patient_id,
                   series=label if anonymous else series.series_description,
                   modality=series.modality, view=view, id=f"M{len(rows)+1:03}",
                   kind=KINDS.get(kind, kind), slice=slice_index+1 if slice_index is not None else None, phase=phase)
        if len(pose) >= 11:
            row["_plane_pose"] = pose[:11]
            row["origin"] = " / ".join(f"{v:.7g}" for v in pose[2:5])
            row["orientation"] = " / ".join(f"{v:.7g}" for v in pose[5:11])
        return row

    def add_reference(view, row, item, frame, source, *, analysis=False, annotation=False):
        if not source.get("kind") and str(view.viewport_config.viewport_type.value) == "stack":
            request = replace(view._build_render_request(initial=False), slice_index=item.slice_index)
            source = capture_request(request) | source
        display = display_parameters(view)
        params = source.get("parameters", {})
        sampling = params.get("phase_identifier")
        if source.get("kind") == "mpr":
            # Rows are selected after grouping. Only share requests with
            # identical sampling, including the fallback grid of older records.
            grids = getattr(source.get("navigation"), "view_grids", None) if params.get("mpr_grid") is None else None
            sampling = fingerprint(({k: params[k] for k in sorted(params) if k not in display},
                                    grids, source.get("cpr")))
        key = (view.viewportId, repr(frame), sampling,
               source.get("pixelFingerprint"), source.get("sourcePixelFingerprint"),
               source.get("annotationPixels"), analysis, annotation, source.get("frameIndex"), source.get("checkPlane"))
        picture = picture_groups.get(key)
        if picture is None:
            picture = dict(source=source, frame=frame, display=display, rows=[], measurements=[],
                analysis=analysis, verify_only=annotation or not include_images, anonymous=anonymous,
                verify_stack=verify_analyses and not analysis and source.get("kind") == "stack",
                caption=_msg("text.0389", value1=row["patient"], value2=row["series"],
                             value3=row["view"], value4=reference_slice_label(row)))
            picture_groups[key] = picture
            pictures.append(picture)
        picture["rows"].append(row)
        # Text is a table row, never burned into the reference illustration.
        if annotation or not include_images:
            return
        picture["measurements"].append((row["id"], item))
        if "source_paths" not in picture:
            from voxplane.core.report_sources import report_instances
            picture["source_paths"] = {i.path for i in report_instances(catalog, row)}
            sources.update(picture["source_paths"])

    for tab in tabs:
        if tab is None: continue
        for view in tab.viewports_by_id.values():
            measure = getattr(view, "_measure_controller", None)
            if measure is None: continue
            if measure.has_active_transaction or getattr(view._text_annotation_controller, "_draft_id", None):
                raise ValueError(_msg('text.0383'))
            view_type = view.viewport_config.viewport_type.value
            stack = view_type == "stack"
            # The default viewport role "image" is shared by a stack and
            # all three MPR views. Keep a comparison side if one is present.
            key = view.viewportRole or view_type
            role = {"left": _msg("compare.leftImage"), "right": _msg("compare.rightImage"),
                    "image": "2D", "stack": "2D", "fusion": _msg("text.0387"),
                    "ct": "CT", "pet": "PET", "mip": "MIP"}.get(key, key)
            if key in ("a", "b") and view_type in ("axial", "coronal", "sagittal"):
                role = key.upper()
            for item in measure.committed_measurements:
                mid = item.measurement_id
                kind = "angle" if isinstance(item, AngleMeasurement) else str(item.kind)
                if stack and kind != "arrow":
                    from voxplane.application.view_capabilities import permits_measurement_result
                    series = catalog.get_series(item.series_uid)
                    if series and 0 <= item.slice_index < len(series.instances):
                        source = series.instances[item.slice_index]
                        if not permits_measurement_result(source):
                            # Keep the historic item in the workspace, without
                            # issuing a new length from an unverified image scale.
                            continue
                frame, source = measure.frame_for(mid), measure.source(mid)
                label = role
                if view_type in ("axial", "coronal", "sagittal"):
                    details = report_frame_details(frame, source, view_type=view_type)
                    plane = _msg("plane." + measurement_plane(view_type, details[1] if details else None))
                    label = f"{role} / {plane}" if key in ("a", "b", "left", "right", "ct", "pet", "fusion") else plane
                row = base(item.series_uid, label, kind, item.slice_index, frame, item.sop_instance_uid,
                           view_type=view_type, source=source)
                row["result_id"] = result_id(kind, mid)
                row["revision"] = fingerprint((item, source, measure.presentation(mid))).hex()
                if isinstance(item, LengthMeasurement) and kind in ("length", "curve"):
                    row["length_mm"] = item.length_mm
                elif isinstance(item, AngleMeasurement): row["angle_deg"] = item.angle
                elif isinstance(item, RoiMeasurement):
                    for key in ("width_mm", "height_mm", "area_mm2", "perimeter_mm", "pixel_count", "mean", "std", "minimum", "maximum", "unit"):
                        row[key] = getattr(item.metrics, key)
                # User-entered names may contain identity, like text annotations.
                row["name"] = "" if anonymous else measure.measurement_name(item)
                rows.append(row)
                if not matches_report_sampling(row, frame, source):
                    row["_invalid_sampling"] = True
                elif include_images or (verify_analyses and (stack or source.get("checkPlane"))):
                    add_reference(view, row, item, frame, source)
            for kind, controller in (("MTF", getattr(view, "mtfController", None)),
                                     ("FWHM", getattr(view, "fwhmController", None))):
                if controller is None or view.viewport_config.series_meta.presentation_only:
                    continue
                if controller.roiController.has_active_transaction:
                    raise ValueError(_msg('text.0383'))
                for record in controller.completed_records:
                    roi, result = record["roi"], record["presented"]
                    row = base(roi.series_uid, role, kind, roi.slice_index, record["frame"], roi.sop_instance_uid,
                               view_type="stack")
                    row["result_id"] = result_id(kind, roi.measurement_id)
                    row["revision"] = fingerprint((roi, record.get("fingerprint"), record.get("timestamp"))).hex()
                    row.update(actual_method=actual_method_text(result.analysis_method),
                               profile_warnings=record["warnings"])
                    if kind == "MTF":
                        # The immutable record uses lp/mm regardless of the current chart unit.
                        for axis in ("x", "y"):
                            values = getattr(result, axis)
                            for metric in ("mtf50", "mtf10"):
                                withheld = controller.frequency_withheld(result, values, metric)
                                row[f"{metric}_{axis}"] = None if withheld else getattr(values, metric)
                    else:
                        angle = record["preferences"]["rampThicknessAngle"]
                        row.update(fwhm_mm=result.fwhm, slice_thickness_mm=ramp_slice_thickness(result.fwhm, angle),
                                   angle_deg=angle, profile_direction=result.direction.upper())
                    rows.append(row)
                    if include_images or verify_analyses:
                        add_reference(view, row, roi, record["frame"], {
                            "verifySourceSpacing": True, "pixelFingerprint": record.get("fingerprint", ""),
                            "frameIndex": record.get("source", {}).get("frameIndex")}, analysis=True)
            for item in view._text_annotation_controller._annotations.values():
                row = base(view.viewport_config.series_uid, role, "text", item.slice_index, item.frame_key,
                           view_type=view_type)
                row["result_id"] = result_id("text", item.annotation_id)
                pixels = view._text_annotation_controller.source_pixels(item.annotation_id)
                plane = view._text_annotation_controller.plane_source(item.annotation_id)
                row["revision"] = fingerprint((item, pixels, plane) if plane else (item, pixels)).hex()
                row["text"] = "" if anonymous else item.text
                rows.append(row)
                if not matches_report_sampling(row, item.frame_key, plane):
                    row["_invalid_sampling"] = True
                elif verify_analyses and view.viewport_config.viewport_type.value == "stack":
                    add_reference(view, row, item, item.frame_key, {"annotationPixels": pixels}, annotation=True)
                elif verify_analyses and plane.get("checkPlane"):
                    add_reference(view, row, item, item.frame_key, plane, annotation=True)
        voi = getattr(tab, "_voi_controller", None)
        if voi is not None:
            if voi.busy or voi._draft:
                raise ValueError(_msg('text.0390'))
            for item in voi.records:
                result = voi.evaluations.get(item["id"])
                row = base(item["series"], _msg('text.0392'), item["kind"])
                phase_index = item.get("phase")
                phase_identifier = None
                if phase_index is not None:
                    # Saved region phases index the tab's original phase list,
                    # which can differ from an expanded/reordered catalog.
                    identifiers = tab._phase_identifiers
                    if not isinstance(phase_index, int) or not 0 <= phase_index < len(identifiers):
                        raise ValueError(_msg("results.changedSource"))
                    phase_identifier = identifiers[phase_index]
                    catalog_identifiers = catalog.get_series(item["series"]).phase_identifiers
                    if phase_identifier not in catalog_identifiers:
                        raise ValueError(_msg("results.changedSource"))
                    row["_phase_identifier"] = phase_identifier
                    row["phase"] = catalog_identifiers.index(phase_identifier) + 1
                row["result_id"] = result_id(item["kind"], item["id"])
                row["revision"] = fingerprint((item, phase_identifier)).hex()
                row["unit"] = item["unitLabel"]
                if result is not None:
                    row.update(region_metrics(result))
                elif region_jobs is not None:
                    # Own mutable masks and metadata before edits, deletion,
                    # phase changes or tab closure can affect this report.
                    region_jobs.append((row, deepcopy(item), phase_identifier))
                elif not metadata_only:
                    raise ValueError(_msg('text.0391'))
                rows.append(row)
    if not rows: raise ValueError(_msg('text.0393'))
    if anonymous:
        for row in rows:
            redact_report_labels(row)
    return rows, pictures, sources


def evaluate_report_regions(jobs, catalog, cancelled):
    """Complete frozen region rows without touching live views or their cache."""
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.core.render_cancellation import render_cancellation, check_render_cancelled

    volumes = VolumeManager(maximum_cache_bytes=256 * 1024**2)
    with render_cancellation(cancelled):
        for row, record, phase_identifier in jobs:
            check_render_cancelled()
            series = catalog.get_series(record["series"])
            volume = volumes.get_or_build(series, phase_identifier).in_unit(record["unit"])
            result = evaluate_region(volume, record)
            check_render_cancelled()
            row.update(region_metrics(result))


def _reference_label(start, text, metrics, image, occupied, gap):
    """Fit the ID close to the first sample, clear of lines and earlier IDs."""
    w, h = metrics.horizontalAdvance(text) + 6, metrics.height() + 2
    right = start.x() + gap
    left = start.x() - gap - w
    bounds = image.rect()
    fallback = None
    for row in range(3):
        offset = gap + row * (h + 3)
        for x in (right, left):
            for y in (start.y() - h - offset, start.y() + offset):
                box = QRectF(min(max(0, bounds.width() - w), max(0., x)),
                             min(max(0, bounds.height() - h), max(0., y)), w, h)
                if not occupied.intersects(box.adjusted(1-gap, 1-gap, gap-1, gap-1)):
                    return box
                if fallback is None:
                    fallback = box
    return fallback


def report_images(pictures):
    output = []
    for picture in pictures:
        caption, source, measurements = picture[:3]
        image = source.convertToFormat(QImage.Format_RGB32)
        if len(picture) > 3:
            spacing = picture[3]
            # Full-plane reference images preserve physical aspect, including
            # anisotropic originals and reconstructed sampling grids.
            aspect = source.width() * spacing.column / (source.height() * spacing.row)
            extent = max(512, source.width(), source.height())
            width, height = ((extent, max(1, round(extent / aspect))) if aspect >= 1
                             else (max(1, round(extent * aspect)), extent))
            image = image.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        sx, sy = image.width()/source.width(), image.height()/source.height()
        painter = QPainter(image)
        font = QFont()
        font.setPixelSize(max(12, round(image.width() / 50)))
        painter.setFont(font)
        painter.setRenderHint(QPainter.Antialiasing)
        ink = QColor("#ffe161")
        width = max(1.0, image.width() / 450)
        edge = QColor(0, 0, 0, 190)
        pens = (QPen(edge, width + max(1.6, width)), QPen(ink, width))
        for pen in pens:
            pen.setJoinStyle(Qt.RoundJoin)
            pen.setCapStyle(Qt.RoundCap)

        def centre(point):
            # ImagePoint(0, 0) is the centre of the first sample, whereas the
            # painter's origin is the corner of the scaled reference image.
            return QPointF((point.column + .5) * sx, (point.row + .5) * sy)

        occupied = QPainterPath()
        labels = []
        for entry in measurements:
            identifier, item = entry if isinstance(entry, tuple) else ("", entry)
            geometry = item.points
            if getattr(item, "kind", None) == "curve":
                from voxplane.core.curve_geometry import sample_curve
                geometry = sample_curve(geometry)
            if isinstance(item, RoiMeasurement) and item.kind == "freehand":
                from voxplane.core.freehand_roi import roi_outline
                geometry = roi_outline(geometry, item.smooth)
            points = [centre(point) for point in geometry]
            outline = QPainterPath()
            head = None
            if isinstance(item, RoiMeasurement):
                if item.kind == "freehand":
                    outline.addPolygon(QPolygonF(points))
                    outline.closeSubpath()
                else:
                    rect = QRectF(points[0], points[1]).normalized()
                    if item.kind == "ellipse":
                        outline.addEllipse(rect)
                    else:
                        outline.addRect(rect)
            else:
                outline.addPolygon(QPolygonF(points))
                if getattr(item, "kind", None) == "arrow" and len(points) >= 2:
                    import math
                    a, tip = points[-2:]
                    angle = math.atan2(tip.y()-a.y(), tip.x()-a.x())
                    size = max(8., image.width()/45)
                    wings = [QPointF(tip.x()-size*math.cos(angle+d), tip.y()-size*math.sin(angle+d))
                             for d in (-.45, .45)]
                    head = QPolygonF([tip, *wings])
            for pen in pens:
                painter.strokePath(outline, pen)
                if head is not None:
                    painter.setPen(pen)
                    painter.setBrush(pen.color())
                    painter.drawPolygon(head)
                    painter.setBrush(Qt.NoBrush)
            occupied.addPath(outline)
            if head is not None:
                occupied.addPolygon(head)
            if identifier:
                labels.append((centre(item.points[0]), identifier))
        gap = max(4, pens[0].widthF() / 2 + 2)
        for start, identifier in labels:
            box = _reference_label(start, identifier, painter.fontMetrics(), image, occupied, gap)
            painter.fillRect(box, edge)
            painter.setPen(ink)
            painter.drawText(box, Qt.AlignCenter, identifier)
            occupied.addRect(box)
        painter.end()
        output.append((caption, image))
    return output


class MeasurementReportController(QObject):
    _i18n_message = Signal()
    changed = Signal()
    completed = Signal(object, bool, str)
    previewReady = Signal(bytes, object, object)
    progressChanged = Signal(float)

    def __init__(self, workspace, catalog, parent=None):
        super().__init__(parent)
        from voxplane.ui.controller.report_preview_controller import ReportPreviewController
        self._preview = ReportPreviewController(self)
        self._preview_saved_message = ""
        self._preview.saved.connect(self._preview_saved)
        self.previewReady.connect(self._accept_preview)
        self._selection_rows = None
        self._preview_guard = None
        self.workspace, self.catalog = workspace, catalog
        self._settings_controller = resolve_settings(parent)
        self._busy = self._error = self._closed = False
        self._message = ""
        self._result_path = ""
        self._cancel = Event()
        self._progress = 0.0
        self.progressChanged.connect(self._set_progress)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="measurement-report")
        self.completed.connect(self._finish)

    @Slot(str)
    def _preview_saved(self, path):
        self._finish(self._preview_saved_message, False, path)

    @Slot(bytes, object, object)
    def _accept_preview(self, data, saved_message="", source_guard=None):
        if not self._closed and not self._cancel.is_set():
            from voxplane.i18n.messages import localize
            path = Path(self._settings_controller.exportDirectory) / localize(_msg('text.0396', value1='pdf'))
            self._preview_saved_message = saved_message
            self._preview.set_pdf(data, suggested_path=path, guard=self._preview_guard, source_guard=source_guard)

    def _current_study_rows(self, rows):
        view = self.workspace.activeViewport
        uid = view.viewport_config.series_uid if view is not None else None
        series = self.catalog.get_series(uid) if uid else None
        if series is None: raise ValueError(_msg("results.invalidSource"))
        owner = study_owner(series)
        return [r for r in rows if r['_study_owner'] == owner]

    def _selection_snapshot(self, all_tabs, current_study, anonymous=True):
        # A selection needs the mask fingerprint, never a second full mask.
        rows, _, _ = capture_results(self.workspace, self.catalog, all_tabs=all_tabs,
                                     anonymous=anonymous, metadata_only=True)
        return self._current_study_rows(rows) if current_study else rows

    @Slot(bool, result='QVariantList')
    @Slot(bool, bool, result='QVariantList')
    def availableResults(self, all_tabs, current_study=False):
        try:
            rows = self._selection_snapshot(all_tabs, current_study)
            self._selection_rows = deepcopy(rows)
            return [dict(id=r['id'], label=f"{r['id']} · {r['kind']} · {r['patient']} / {r['series']} · {r['view']}") for r in rows]
        except ValueError:
            self._selection_rows = None
            return []

    @Property(QObject, constant=True)
    def previewController(self): return self._preview

    @Slot(bool, 'QVariantMap', 'QVariantMap', 'QVariantList', result=bool)
    @Slot(bool, 'QVariantMap', 'QVariantMap', 'QVariantList', bool, result=bool)
    def previewReport(self, all_tabs, options, content, selected_ids, current_study=False):
        self._preview.clear()
        return self.export_to(None, format='pdf', all_tabs=all_tabs,
                              options=options, content=content, selected_ids=selected_ids, current_study=current_study)

    @Property(float, notify=changed)
    def progress(self):
        return self._progress

    @Slot(float)
    def _set_progress(self, value):
        self._progress = value
        self.changed.emit()

    @Slot()
    def cancelPreview(self):
        self.cancel()
        self._preview.clear()

    @Slot()
    def cancel(self):
        self._cancel.set()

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

    @Slot(str, bool, bool, bool)
    @Slot(str, bool, bool, bool, bool)
    def exportReport(self, format, all_tabs=False, anonymous=True, include_images=False, current_study=False):
        if self._closed or self._busy: return
        suffix = "pdf" if format == "pdf" else "csv"
        try:
            dialog_rows = deepcopy(self._selection_snapshot(all_tabs, current_study, anonymous))
            unchanged = self.catalog.source_check(row["_series_uid"] for row in dialog_rows)
        except (ValueError, OSError, MemoryError) as error:
            self._finish(report_error(error), True)
            return
        path = QFileDialog.getSavePath(None, _msg('text.0395'), _msg('text.0396', value1=suffix),
                                       f"{suffix.upper()} (*.{suffix})", "." + suffix)
        if not path or not isValid(self) or self._closed or self._busy:
            return
        if not unchanged():
            self._finish(_msg("inventory.changed"), True)
            return
        self.export_to(path, format=suffix, all_tabs=all_tabs, anonymous=anonymous, include_images=include_images,
                       current_study=current_study, dialog_rows=dialog_rows)

    def export_to(self, path, *, format="csv", all_tabs=False, anonymous=True, include_images=False,
                  options=None, content=None, selected_ids=None, current_study=False, dialog_rows=None):
        if self._busy or self._closed: return False
        try:
            from voxplane.core.report_options import validate_options, validate_content
            options = validate_options(options if options is not None else dict(anonymous=anonymous, includeImages=include_images))
            content = validate_content(content)
            anonymous, include_images = options['anonymous'], options['includeImages']
            if format not in ("csv", "pdf"): raise ValueError(_msg('text.0397'))
            region_jobs = []
            rows, pictures, sources = capture_results(self.workspace, self.catalog, all_tabs=all_tabs,
                anonymous=anonymous, include_images=include_images and format == "pdf", region_jobs=region_jobs,
                verify_analyses=True)
            study_rows = self._current_study_rows(rows) if current_study else rows
            if not study_rows: raise ValueError(_msg("text.0393"))
            if dialog_rows is not None and dialog_rows != study_rows:
                raise ValueError(_msg("inventory.changed"))
            study_ids = {r["id"] for r in study_rows}
            if selected_ids or path is None:
                current = study_rows if anonymous else self._selection_snapshot(all_tabs, current_study)
                if selected_ids and (self._selection_rows is None or current != self._selection_rows):
                    raise ValueError(_msg("inventory.changed"))
            self._preview_guard = None
            if path is None:
                frozen = deepcopy(current)
                unchanged = self.catalog.source_check(row["_series_uid"] for row in frozen)
                def check_preview():
                    if not unchanged() or self._selection_snapshot(all_tabs, current_study) != frozen:
                        raise ValueError(_msg("inventory.changed"))
                self._preview_guard = check_preview
            if selected_ids or current_study:
                selected = set(selected_ids) if selected_ids else study_ids
                if selected - study_ids:
                    raise ValueError(_msg("inventory.changed"))
                rows = [row for row in rows if row['id'] in selected]
                for picture in pictures:
                    picture['rows'] = [r for r in picture['rows'] if r['id'] in selected]
                    picture['measurements'] = [m for m in picture['measurements'] if m[0] in selected]
                pictures = [p for p in pictures if p['rows']]
                sources = {path for p in pictures for path in p.get('source_paths', ())}
                region_jobs = [j for j in region_jobs if j[0]['id'] in selected]
            if format == 'pdf' and len({row['_patient_key'] for row in rows}) > 1:
                raise ValueError(_msg("inventory.patient"))
        except (ValueError, OSError) as error:
            self._finish(report_error(error), True)
            return False
        return self._submit_report(path, rows, pictures, sources, region_jobs, format,
                                   anonymous, options, content)

    def _submit_report(self, path, rows, pictures, sources, region_jobs, format, anonymous, options, content,
                       *, research=False):
        from voxplane.application.series_catalog import SeriesCatalog
        catalog = SeriesCatalog()
        catalog._series_by_uid = self.catalog.snapshot()
        check_output = self.catalog.check_output_path
        self._cancel = Event()
        self._progress = 0.0
        translations = snapshot()
        decimal_places = self._settings_controller.section("measurement")["decimalPlaces"]
        self._busy, self._error = True, False
        self._message = _msg('report.preparingPreview') if path is None else _msg('text.0398')
        self._result_path = ""
        self.changed.emit()
        def write():
            from voxplane.core.report_sources import ReportSources
            # Only selected results can block a report. A table-only MPR
            # has no reference rendering step to verify its sampling request.
            for row in rows:
                if row.get("_invalid_sampling"):
                    raise ValueError(_msg("report.analysisUnavailable", id=row["id"]))
            original = ReportSources.capture(rows, catalog, self._cancel, check_output)
            evaluate_report_regions(region_jobs, catalog, self._cancel)
            if anonymous and sources:
                from voxplane.core.series_export import ExportError, checked_source
                for source in sources:
                    if self._cancel.is_set():
                        raise InterruptedError()
                    try:
                        with checked_source(Path(source), None, anonymous=True):
                            pass
                    except FileNotFoundError:
                        continue  # Per-reference rendering records the unavailable source.
                    except (InterruptedError, ExportError):
                        raise
                    except Exception as exc:
                        raise ValueError(_msg("text.0455")) from exc
            warnings = []
            rendered = []
            if pictures:
                from voxplane.ui.report_reference_images import render_references
                rendered, warnings = render_references(pictures, catalog, self._cancel, self.progressChanged.emit)
            if self._cancel.is_set():
                raise InterruptedError()
            images = report_images(rendered)
            if research:
                from voxplane.qt_export.workspace_results import verify_volumes, research_csv
                if warnings:
                    raise ValueError(_msg("inventory.changed"))
                images.extend(verify_volumes(rows, catalog, self._cancel, options["includeImages"]))
            if format == "csv":
                data = (research_csv(rows) if research else
                        csv_bytes(rows, translations=translations, decimal_places=decimal_places))
            else:
                data = pdf_bytes(rows, anonymous=anonymous, images=images, translations=translations,
                                 decimal_places=decimal_places, options=options, content=content)
            notice = _msg("report.missingImages", value1=len(warnings)) if warnings else ""
            saved = _msg('text.0399', value1=len(rows)) + ("\n" + notice if notice else "")
            def verify_before_commit():
                if self._cancel.is_set():
                    raise InterruptedError()
                original.verify(path)
                if self._cancel.is_set():
                    raise InterruptedError()

            if path is None:
                verify_before_commit()
                self.previewReady.emit(data, saved, original.verify)
                return notice, ""
            # Cancellation stays responsive through flush and source validation.
            # Once the atomic replacement succeeds the file must be reported.
            atomic_write(path, data, before_replace=verify_before_commit)
            return saved, completed_path(path)

        def done(future):
            result_path = ""
            try:
                message, result_path = future.result()
                error = False
            except InterruptedError:
                message, error = _msg("report.cancelled"), False
            except Exception as exc:
                message, error = report_error(exc, saving=path is not None), True
            if not self._closed:
                self.completed.emit(message, error, result_path)
        return submit_job(self._executor, write, done) is not None

    @Slot(object, bool, str)
    def _finish(self, message, error, path=""):
        self._busy, self._message, self._error = False, message, error
        self._result_path = path if not error else ""
        self.changed.emit()

    def shutdown(self):
        self._closed = True
        self.cancel()
        self._preview.clear()
        self._executor.shutdown(wait=True, cancel_futures=True)
