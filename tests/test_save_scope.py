"""The destination chosen in a native save dialog belongs to one document."""
import csv
from dataclasses import replace
import shutil

import numpy as np
import pytest

from test_dicom_tags import qt_app, wait_until
from test_dicom_results import source
from test_segmentation_exchange import exchange
from test_workspace_persistence import draw_length, populated_app
from test_workspace_results import results
from test_series_sidebar import phantom_series
from voxplane.model import DicomFolderScanSnapshot
from voxplane.core.segmentation_masks import mask_record
from voxplane.i18n.widgets import QFileDialog, QMessageBox
from voxplane.qt_export.measurement_report import pdf_bytes
from voxplane.ui.controller.report_preview_controller import ReportPreviewController


def replace_source_files(catalog, uid, tmp_path):
    """Re-index the same UIDs from a new set of files."""
    from isotome_core.source_identity import file_revision

    original = catalog.get_series(uid)
    root = tmp_path / "rescan"
    root.mkdir()
    instances = []
    for index, item in enumerate(original.instances):
        path = root / f"{index}.dcm"
        shutil.copyfile(item.path, path)
        instances.append(replace(item, path=path, source_revision=file_revision(path)))
    updated = replace(original, instances=tuple(instances))
    catalog.update(DicomFolderScanSnapshot(root, len(instances), len(instances), 0, [updated]))
    assert catalog.get_series(uid) is updated


@pytest.mark.parametrize("channel", ["report", "sr"])
@pytest.mark.parametrize("edit", ["unrelated", "measurement"])
def test_planar_result_selection_ignores_other_imports(qt_app, source, tmp_path, monkeypatch, channel, edit):
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    series, _ = source
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        count = len(series.instances)
        scan = DicomFolderScanSnapshot(tmp_path, count, count, 0, [series])
        app.panelController.update_series_session(scan)
        app.panelController._update_series_record(scan)
        app.workspaceController.createTab(series.series_instance_uid, "CT", "2d")
        wait_until(lambda: app.workspaceController.activeLoadState.status == "ready")
        out = tmp_path / "output"
        out.mkdir()
        original = draw_length(app.workspaceController.activeViewport)
        chosen = []

        def choose(*args):
            chosen.append(True)
            if edit == "unrelated":
                other = phantom_series(tmp_path, 2, "OTHER-ID", "1.2.3.2", "20260904")
                app._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [other]))
                assert app._series_catalog.get_series(series.series_instance_uid) is series
            else:
                app.workspaceController.activeViewport._measure_controller.clear_all()
                assert draw_length(app.workspaceController.activeViewport) != original
            return str(out) if channel == "sr" else (str(out / "results.csv"), "")

        if channel == "sr":
            monkeypatch.setattr(QFileDialog, "getExistingDirectory", choose)
            controller = app.exportController.dicomResults
            controller.exportResults("sr")
        else:
            monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
            controller = app.exportController.measurementReport
            controller.exportReport("csv", False, True, False)
        wait_until(lambda: not controller.busy)
        assert chosen and controller.isError == (edit == "measurement"), controller.message
        assert bool(list(out.iterdir())) == (edit == "unrelated")
    finally:
        app.shutdown()


def test_dicom_directory_is_not_reused_after_switching_workspace(qt_app, tmp_path, monkeypatch):
    app, _ = populated_app(tmp_path)
    try:
        controller = app.exportController
        folder = tmp_path / "destination"
        folder.mkdir()

        def choose(*args):
            doc = app.workspaceDocumentController
            monkeypatch.setattr(doc, "_ask_new_workspace", lambda: QMessageBox.Discard)
            assert doc.newWorkspace()
            return str(folder)

        monkeypatch.setattr(QFileDialog, "getExistingDirectory", choose)
        controller.exportDicom(False)
        wait_until(lambda: not controller.busy)
        assert not list(folder.iterdir())
        assert controller.isError and not controller.resultPath
    finally:
        app.shutdown()


@pytest.mark.parametrize("kind", ["seg", "sr", "nrrd"])
@pytest.mark.parametrize("edit", ["name", "mask", "source"])
def test_result_folder_requires_the_same_reviewed_segments(exchange, tmp_path, monkeypatch, kind, edit):
    _, tab, controller = exchange
    voi = tab.voiController
    volume, = voi.sources.values()
    record, evaluation = mask_record(volume, np.ones((1, 2, 2), bool), (0, 0, 0), name="Original")
    voi.add_masks([record], {record["id"]: evaluation})
    folder = tmp_path / "destination"
    folder.mkdir()
    chosen = []

    def choose(*args):
        chosen.append(True)
        if edit == "name":
            voi.renameItem(record["id"], "Revised")
            assert voi.current_records[0]["name"] == "Revised"
        elif edit == "source":
            replace_source_files(controller.catalog, volume.series_uid, tmp_path)
        else:
            voi.evaluations[record["id"]].mask[0, 0, 0] = False
        return str(folder)

    def save():
        if kind == "nrrd":
            controller.exportNrrd()
        else:
            controller.exportResults(kind)
        wait_until(lambda: not controller.busy)

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", choose)
    save()
    assert chosen and not list(folder.iterdir())
    assert controller.isError and not controller.resultPath
    if edit == "source":
        return  # The open volume intentionally still refers to the old files.
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(folder))
    save()
    assert not controller.isError and controller.resultPath
    assert list(folder.iterdir())


@pytest.mark.parametrize("output", ["csv", "pdf"])
def test_measurement_save_rejects_new_files_with_identical_uids(qt_app, tmp_path, monkeypatch, output):
    app, series = populated_app(tmp_path)
    try:
        report = app.exportController.measurementReport
        draw_length(app.workspaceController.activeViewport)
        target = tmp_path / ("review." + output)
        chosen = []

        def choose(*args):
            chosen.append(True)
            replace_source_files(app._series_catalog, series.series_instance_uid, tmp_path)
            return str(target), ""

        monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
        report.exportReport(output, False, True, False)
        wait_until(lambda: not report.busy)
        assert chosen and not target.exists()
        assert report.isError and not report.resultPath
    finally:
        app.shutdown()


@pytest.mark.parametrize("same_bytes", [False, True])
def test_pdf_save_cannot_switch_to_a_new_preview(qt_app, tmp_path, monkeypatch, same_bytes):
    preview = ReportPreviewController()
    first = pdf_bytes([], content={"title": "First"})
    second = first if same_bytes else pdf_bytes([], content={"title": "Replacement"})
    destination = tmp_path / "first.pdf"
    destination.write_bytes(b"existing")
    saved = []
    preview.saved.connect(saved.append)
    try:
        assert preview.set_pdf(first)

        def choose(*args):
            assert preview.set_pdf(second)
            return str(destination), "PDF"

        monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
        returned = preview.save()
        assert destination.read_bytes() == b"existing"
        assert not returned and not saved and preview.ready
        fresh = tmp_path / "second.pdf"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(fresh), "PDF"))
        assert preview.save() and saved == [str(fresh)]
        assert fresh.read_bytes() == second
    finally:
        preview.clear()


@pytest.mark.parametrize("scope", ["tab", "study", "all"])
@pytest.mark.parametrize("anonymous", [True, False])
def test_csv_does_not_export_a_changed_measurement_set(qt_app, tmp_path, monkeypatch, scope, anonymous):
    app, series = populated_app(tmp_path)
    try:
        report = app.exportController.measurementReport
        workspace = app.workspaceController
        draw_length(workspace.activeViewport)
        other = phantom_series(tmp_path, 2, "OTHER-ID", "1.2.3.2", "20260904")
        assert other.series_instance_uid != series.series_instance_uid
        scan = DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [other])
        assert app.panelController.update_series_session(scan)
        app.panelController._update_series_record(scan)
        target = tmp_path / "original.csv"
        target.write_bytes(b"existing")

        def change_tab(*args):
            workspace.createTab(other.series_instance_uid, "Other", "2d")
            wait_until(lambda: workspace.activeLoadState.status == "ready")
            assert workspace.activeViewport.viewport_config.series_uid == other.series_instance_uid
            draw_length(workspace.activeViewport)
            return str(target), "CSV"

        def choose_report():
            report.exportReport("csv", scope != "tab", anonymous, False, scope == "study")
            wait_until(lambda: not report.busy)

        monkeypatch.setattr(QFileDialog, "getSaveFileName", change_tab)
        choose_report()
        assert target.read_bytes() == b"existing"
        assert report.isError and not report.resultPath and report.message
        fresh = tmp_path / "other.csv"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(fresh), "CSV"))
        choose_report()
        assert not report.isError and report.resultPath == str(fresh.resolve())
        rows = list(csv.DictReader(fresh.read_text("utf-8-sig").splitlines()))
        assert len(rows) == (2 if scope == "all" else 1)
        assert ("OTHER-ID" in fresh.read_text("utf-8-sig")) is not anonymous
    finally:
        app.shutdown()


def test_inventory_csv_keeps_selection_order_and_rejects_a_replacement(results, tmp_path, monkeypatch):
    app, _ = results
    inventory = app.workspaceResults
    inventory.refresh("study")
    selection = [row["key"] for row in inventory.rows]
    assert len(selection) == 2
    inventory.select(selection)
    path = tmp_path / "inventory.csv"
    path.write_bytes(b"existing")

    def choose(*args):
        inventory.select(selection[::-1])
        return str(path), "CSV"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    inventory.saveCsv()
    wait_until(lambda: not inventory.report.busy)
    assert path.read_bytes() == b"existing" and inventory.error
    assert not inventory.report.resultPath
    fresh = tmp_path / "new-order.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(fresh), "CSV"))
    inventory.saveCsv()
    wait_until(lambda: not inventory.report.busy)
    assert not inventory.error and not inventory.report.isError
    rows = list(csv.DictReader(fresh.read_text("utf-8-sig").splitlines()))
    assert [row["result_id"] for row in rows] == selection[::-1]


@pytest.mark.parametrize("switch", ["new", "restore"])
def test_save_as_cannot_replace_a_document_with_a_different_workspace(qt_app, tmp_path, monkeypatch, switch):
    app, _ = populated_app(tmp_path)
    try:
        doc = app.workspaceDocumentController
        saved = tmp_path / "previous.voxworkspace"
        assert doc.save_to(saved)
        wait_until(lambda: not doc.busy)
        assert not doc.isError
        draw_length(app.workspaceController.activeViewport)
        target = tmp_path / "target.voxworkspace"
        target.write_bytes(saved.read_bytes())
        original = target.read_bytes()
        monkeypatch.setattr(doc, "_ask_new_workspace", lambda: QMessageBox.Discard)

        def choose(*args):
            if switch == "new":
                assert doc.newWorkspace()
            else:
                assert doc.restore_from(saved)
                wait_until(lambda: not doc.busy)
                assert not doc.isError
            return str(target), ""

        monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
        returned = doc.saveAs()
        wait_until(lambda: not doc.busy)
        assert target.read_bytes() == original and not returned
        assert doc._path != str(target)
        fresh = tmp_path / "fresh.voxworkspace"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(fresh), ""))
        assert doc.saveAs()
        wait_until(lambda: not doc.busy)
        assert fresh.is_file() and not doc.isError
    finally:
        app.shutdown()
