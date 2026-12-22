"""Explicit, version-checked selections across open and retained workspace tabs."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import time

from PySide6.QtCore import QObject, Property, Signal, Slot, QTimer
from shiboken6 import isValid

from voxplane.application.measurement_values import format_length_mm, report_slice_number
from voxplane.core.measurement_format import format_measurement
from voxplane.i18n import error_message, localize, message
from voxplane.i18n.qt import translated_property
from voxplane.i18n.widgets import QFileDialog
from voxplane.ui.workspace_results import collect_results, reference_slice_label
from voxplane.ui.report_errors import report_error
from voxplane.ui.workspace_snapshot import view_key
from .measurement_report_controller import MeasurementReportController, KINDS


KINDS = dict(KINDS, radiomics=message("ctAi.radiomics"), nodules=message("ctAi.nodules"),
             renalCysts=message("ai.task.renalCysts"))


def _display(row, places):
    metrics = []
    for field, unit in (("length_mm", "mm"), ("angle_deg", "°"), ("area_mm2", "mm²"),
                        ("volume_cm3", "cm³"), ("estimate_ml", "ml"), ("mean", row["unit"]),
                        ("std", row["unit"]), ("score", "")):
        value = row.get(field)
        if value is not None:
            prefix = {"mean": message("text.0173"), "std": "SD", "score": message("ctAi.score"),
                      "estimate_ml": message("inventory.estimate")}.get(field, "")
            formatted = format_length_mm(value, places) if field == "length_mm" else format_measurement(value, places)
            metrics.append(f"{localize(prefix)} {formatted} {unit or ''}".strip())
    if row["features"]:
        metrics.append(localize(message("inventory.features", count=len(row["features"]))))
    plane = {"stack": "2D", "axial": message("plane.axial"), "coronal": message("plane.coronal"),
             "sagittal": message("plane.sagittal")}.get(row["view"], row["view"])
    location = [row["patient"], row["study"], row["series"], row["modality"], localize(plane)]
    for field in ("phase", "slice"):
        if row[field] is not None:
            value = report_slice_number(row) if field == "slice" else row[field]
            location.append(localize(message("results." + field, value1=value)))
    if row["_closed_key"]:
        location.append(localize(message("inventory.closed")))
    label = localize(KINDS[row["type"]])
    name = localize(row.get("name", ""))
    details = [row["result_id"], "Rev " + row["revision"], row["algorithm"] + " " + row["version"]]
    for key, value in row["features"].items():
        details.append(f"{key}   {format_measurement(value, places)} {row['feature_units'][key]}")
    for field, key in (("pixel_count", "text.0172"), ("origin", "text.0178"), ("orientation", "text.0179")):
        if row.get(field) is not None:
            details.append(f"{localize(message(key))}   {row[field]}")
    return dict(key=row["result_id"], kind=label, series=row["series"] + " · " + row["modality"],
                title=(name + " · " if name else "") + label, value="  ·  ".join(metrics),
                location="  ·  ".join(location), state=row["status"], status=message("inventory." + row["status"]),
                details="\n".join(details), closed=bool(row["_closed_key"]),
                canBatch=row["modality"].upper() == "CT" and row["type"] in ("voi", "segmentation"))


class WorkspaceResultsController(QObject):
    changed = Signal()
    selectionChanged = Signal()
    errorChanged = Signal()
    batchRequested = Signal(object)
    _translated = Signal()

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.workspace = app.workspaceController
        self.catalog = app._series_catalog
        self.document = app.workspaceDocumentController
        self._report = MeasurementReportController(self.workspace, self.catalog, self)
        self._rows = []
        self._selected = []
        self._error = ""
        self._scope = "study"
        self._target = None
        self._poll = QTimer(self, interval=40)
        self._poll.timeout.connect(self._continue_location)
        self.document.restored.connect(self._restored)
        self.document.newWorkspaceCreated.connect(self.clear)

    @Property(QObject, constant=True)
    def report(self):
        return self._report

    @translated_property("QVariantList", notify=_translated, notify_name="_translated", source_notify="changed")
    def rows(self):
        places = self.app.settingsController.section("measurement")["decimalPlaces"]
        return [_display(row, places) for row in self._rows]

    @translated_property(str, notify=_translated, notify_name="_translated", source_notify="changed")
    def exclusions(self):
        counts = Counter(row["status"] for row in self._rows if row["status"] != "ready")
        return "  ·  ".join(f"{localize(message('inventory.' + state))} {count}" for state, count in counts.items())

    @translated_property(str, notify=errorChanged, notify_name="errorChanged")
    def error(self):
        return self._error

    def _set_error(self, value):
        # Feedback changes must not rebuild the list and reset filter or row focus.
        if self._error != value:
            self._error = value
            self.errorChanged.emit()

    @Property("QStringList", notify=selectionChanged)
    def selectedIds(self):
        return list(self._selected)

    @Slot()
    def clear(self):
        self._poll.stop()
        self._target = None
        self.release()

    @Slot()
    def release(self):
        self._rows, self._selected = [], []
        self._set_error("")
        self._report.cancelPreview()
        if not self._report.busy:
            self._report._finish("", False)
        self.changed.emit()
        self.selectionChanged.emit()

    @Slot(str)
    def refresh(self, scope):
        self.clear()
        self._scope = scope
        try:
            self._rows = collect_results(self.workspace, self.catalog, scope)
        except (ValueError, KeyError, TypeError, OSError):
            self._set_error(message("inventory.changed"))
        self.changed.emit()

    @Slot("QStringList")
    def select(self, ids):
        allowed = {row["result_id"] for row in self._rows if row["status"] == "ready"}
        selection = list(dict.fromkeys(key for key in ids if key in allowed))
        if selection == self._selected:
            return
        self._selected = selection
        self._set_error("")
        if not self._report.busy and self._report.message:
            self._report._finish("", False)
        self.selectionChanged.emit()

    def selected_results(self):
        """Resolve exact identities only, preserving selection order and preview aliases."""
        if not self._selected or self.document.restoring:
            raise ValueError(message("inventory.changed"))
        before = {row["result_id"]: row for row in self._rows}
        targets = [before[key] for key in self._selected]
        current = {row["result_id"]: row for row in collect_results(
            self.workspace, self.catalog, self._scope, selection=targets)}
        selected = []
        for key in self._selected:
            row, frozen = current.get(key), before[key]
            if (not row or row["status"] != "ready" or row["revision"] != frozen["revision"]
                    or row["phase"] != frozen["phase"]):
                raise ValueError(message("inventory.changed"))
            selected.append(dict(row, **{field: frozen[field] for field in ("patient", "study", "series")}))
        return selected

    @Slot(result=bool)
    def requestBatch(self):
        try:
            selected = self.selected_results()
            if not all(r["modality"].upper() == "CT" and r["type"] in ("segmentation", "voi")
                       for r in selected):
                raise ValueError(message("inventory.batchOnly"))
            if getattr(getattr(self.app, "ctBatchController", None), "busy", False):
                return False
        except ValueError as error:
            self._set_error(error_message(error))
            return False
        self.batchRequested.emit(selected)
        return True

    @Slot()
    def saveCsv(self):
        rows, selection = self._rows, tuple(self._selected)
        selected = set(selection)
        unchanged = self.catalog.source_check(row["_series_uid"] for row in rows if row["result_id"] in selected)
        path, _ = QFileDialog.getSaveFileName(None, message("inventory.csv"),
            str(Path(self.app.settingsController.exportDirectory) / "Results-v1.csv"), "CSV (*.csv)")
        if not path or not isValid(self) or self._report._closed:
            return
        if not unchanged() or rows is not self._rows or selection != tuple(self._selected):
            self._set_error(message("inventory.changed"))
            return
        self.export_to(path if path.lower().endswith(".csv") else path + ".csv")

    @Slot(bool, result=bool)
    def preview(self, images):
        return self.export_to(None, format="pdf", include_images=images)

    def export_to(self, path, *, format="csv", include_images=False):
        report = self._report
        if report.busy or report._closed:
            return False
        if format == "pdf":
            report.previewController.clear()
        self._set_error("")
        try:
            rows = deepcopy(self.selected_results())
            if format not in ("csv", "pdf"):
                raise ValueError(message("text.0397"))
            if format == "pdf" and len({row["_patient_key"] for row in rows}) > 1:
                raise ValueError(message("inventory.patient"))
            include_images = include_images and format == "pdf"
            pictures, sources = [], set()
            for index, row in enumerate(rows, 1):
                row.update(id=f"M{index:03}", kind=KINDS[row["type"]], name="", research=True)
                if include_images:
                    from voxplane.core.report_sources import report_instances
                    sources.update(i.path for i in report_instances(self.catalog, row))
                source = row.get("_source", {})
                if source.get("kind"):
                    caption = row["id"] + " · " + row["kind"]
                    if row.get("slice"):
                        caption += message("text.0188", value1=reference_slice_label(row))
                    pictures.append(dict(source=source, frame=row["_frame"], display={}, rows=[row],
                        measurements=[(row["id"], row["_item"])], verify_only=not include_images,
                        caption=caption))
                elif "_item" in row and include_images:
                    raise ValueError(message("results.locationUnavailable"))
            frozen = tuple((r["result_id"], r["revision"]) for r in rows)
            unchanged = self.catalog.source_check(row["_series_uid"] for row in rows)

            def guard():
                if not unchanged() or frozen != tuple((r["result_id"], r["revision"]) for r in self.selected_results()):
                    raise ValueError(message("inventory.changed"))

            report._preview_guard = guard
            return report._submit_report(path, rows, pictures, sources, [], format, True,
                                         {"anonymous": True, "includeImages": include_images}, {}, research=True)
        except (ValueError, OSError) as error:
            self._set_error(report_error(error))
            return False

    @Slot(str, result=bool)
    def locate(self, key):
        self._poll.stop()
        self._target = None
        row = next((r for r in self._rows if r["result_id"] == key), None)
        if not row or self.document.busy or row["status"] in ("ambiguous", "missing", "draft"):
            return False
        self._target = row
        if row["_closed_key"]:
            if self.document.reopen_closed(row["_closed_key"]):
                return True
            return self._failed()
        return self._navigate()

    def _failed(self):
        self._poll.stop()
        self._target = None
        self._set_error(message("results.locationUnavailable"))
        return False

    @Slot()
    def _restored(self):
        if self._target and self._target["_closed_key"] and not self.document.isError:
            self._navigate()
        else:
            self.clear()

    def _navigate(self):
        expected = self._target
        rows = collect_results(self.workspace, self.catalog, "open")
        row = next((r for r in rows if r["result_id"] == expected["result_id"]), None)
        if (not row or row["status"] in ("ambiguous", "missing", "draft")
                or row["revision"] != expected["revision"] and expected["status"] != "stale"):
            return self._failed()
        self._target = row
        self.workspace.activateTabId(row["_tab_id"])
        tab = self.workspace.activeTab
        if tab is None or tab.tab_config.tab_id != row["_tab_id"]:
            return self._failed()
        tab.pausePlayback()
        if "_measurement_id" in row:
            view = next((v for v in tab.viewports_by_id.values() if view_key(v) == row["_view_key"]), None)
            if view is None or row["status"] == "stale":
                return self._failed()
            tab.measurementResults.locate(view.viewportId + ":" + row["_measurement_id"])
            self._target = None
            return not tab.measurementResults.message
        if row["_group_index"] is not None:
            group = tab.groups[row["_group_index"]]
            tab.activateViewport(group.activeViewport.viewportId)
        phase = row["_phase_index"]
        if phase is not None:
            tab.setPhaseIndex(phase)
        self._deadline = time.monotonic() + 30
        self._poll.start()
        return self._continue_location()

    @Slot()
    def _continue_location(self):
        row, tab = self._target, self.workspace.activeTab
        if (not row or not tab or tab.tab_config.tab_id != row["_tab_id"]
                or time.monotonic() > self._deadline):
            return self._failed()
        if row["_group_index"] is not None:
            tab = tab.groups[row["_group_index"]]
        voi = tab.voiController
        if (not voi._phase_ready or voi._phase != row["_phase_index"]
                or tab._active_mpr_requests or tab._dirty_mpr_viewport_ids):
            return True
        self._poll.stop()
        volume = voi.sources.get(row["_series_uid"])
        if not volume or row["_volume_fingerprint"] and volume.fingerprint != row["_volume_fingerprint"]:
            return self._failed()
        if "_run_id" in row:
            ai = self.app.ctAnalysisController
            ai.selectRun(tab, row["type"], row["_run_id"])
            run = ai.resultFor(tab, row["type"])
            if not run or run.get("runId", "legacy") != row["_run_id"]:
                return self._failed()
            ai.locateLesion(tab, row["type"], row["_lesion_index"])
        else:
            record = next((r for r in voi.current_records if r["id"] == row["_mask_id"]), None)
            if not record:
                return self._failed()
            if not voi.enabled:
                voi.setEnabled(True)
            voi.select(record["id"])
            if not record["visible"]:
                voi.toggleVisible(record["id"])
            tab.locate_mpr_point(record["region"].center)
            if record["id"] not in voi.evaluations:
                voi._schedule()
        self._target = None
        return True

    def shutdown(self):
        self._poll.stop()
        self._report.shutdown()
