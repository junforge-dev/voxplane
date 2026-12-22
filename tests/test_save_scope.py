"""The destination chosen in a native save dialog belongs to one document."""
import csv
from dataclasses import replace
from pathlib import Path
import shutil
from threading import Event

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


def disconnect_after_commit(monkeypatch, parent):
    resolve = Path.resolve

    def disconnected(path, *args, **kwargs):
        if path.parent == parent and not path.name.startswith(".") and path.exists():
            raise OSError("disconnected private destination")
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", disconnected)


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
        disconnect_after_commit(monkeypatch, out)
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


@pytest.mark.parametrize("channel", ["series", "capture", "preview"])
def test_committed_export_needs_no_further_destination_access(qt_app, tmp_path, monkeypatch, channel):
    from PySide6.QtGui import QImage
    from voxplane.settings.screenshot_presets import validate_options
    from voxplane.ui.controller.screenshot_preview_controller import ScreenshotPreviewController

    app, series = populated_app(tmp_path)
    try:
        folder = tmp_path / "out"
        folder.mkdir()
        disconnect_after_commit(monkeypatch, folder)
        controller = app.exportController
        if channel == "series":
            monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(folder))
            controller.exportDicom(False)
            wait_until(lambda: not controller.busy, timeout=10000)
            assert not controller.isError and controller.resultPath
            output = Path(controller.resultPath)
            assert output.parent == folder
            assert len(list(output.rglob("*.dcm"))) == len(series.instances)
            return
        target = folder / "saved.png"
        image = QImage(100, 50, QImage.Format_RGB32)
        image.fill(0xff887766)
        options = validate_options({"anonymous": True, "revealAfter": False})
        if channel == "capture":
            controller._screenshot_options = options
            controller._save_png(image, target)
            assert not controller.isError and controller.resultPath == str(target)
        else:
            preview = ScreenshotPreviewController()
            saved = []
            preview.saved.connect(saved.append)
            preview.set_image(image, options, target)
            assert preview.save_to(target)
            assert saved == [str(target)]
        assert QImage(str(target)).pixel(0, 0) == 0xff887766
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

        monkeypatch.setattr(QFileDialog, "getSaveFileName", change_tab)
        choose_report()
        assert not report.busy
        assert target.read_bytes() == b"existing"
        assert report.isError and not report.resultPath and report.message
        fresh = tmp_path / "other.csv"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(fresh), "CSV"))
        choose_report()
        # The legal export includes a worker-side flush and atomic replacement.
        wait_until(lambda: not report.busy, timeout=15000)
        assert not report.isError and report.resultPath == str(fresh.resolve())
        rows = list(csv.DictReader(fresh.read_text("utf-8-sig").splitlines()))
        assert len(rows) == (2 if scope == "all" else 1)
        assert ("OTHER-ID" in fresh.read_text("utf-8-sig")) is not anonymous
    finally:
        app.shutdown()


def test_csv_completion_survives_unavailable_destination_after_replace(qt_app, tmp_path, monkeypatch):
    app, _ = populated_app(tmp_path)
    try:
        report = app.exportController.measurementReport
        draw_length(app.workspaceController.activeViewport)
        folder = tmp_path / "out"
        folder.mkdir()
        target = folder / "saved.csv"
        expected = str(target.resolve())
        disconnect_after_commit(monkeypatch, folder)
        assert report.export_to(target)
        wait_until(lambda: not report.busy, timeout=10000)
        assert not report.isError and report.resultPath == expected
        assert len(list(csv.DictReader(target.read_text("utf-8-sig").splitlines()))) == 1
        retry = tmp_path / "retry.csv"
        assert report.export_to(retry)
        wait_until(lambda: not report.busy, timeout=10000)
        assert not report.isError and report.resultPath == str(retry.resolve())
        assert retry.read_bytes() == target.read_bytes()
    finally:
        app.shutdown()


@pytest.mark.parametrize("stage", ["flush", "verify", "committed"])
def test_report_cancel_during_write_keeps_the_actual_outcome(qt_app, tmp_path, monkeypatch, stage):
    from voxplane.core.report_sources import ReportSources
    from voxplane.ui.controller import measurement_report_controller as module

    entered, release, blocked = Event(), Event(), Event()
    write, verify = module.atomic_write, ReportSources.verify

    def pause():
        entered.set()
        if not release.wait(5):
            blocked.set()

    def delayed_write(path, data, **kwargs):
        if stage == "flush":
            pause()
        write(path, data, **kwargs)
        if stage == "committed":
            pause()

    def delayed_verify(self, target=None):
        if stage == "verify":
            pause()
        verify(self, target)

    monkeypatch.setattr(module, "atomic_write", delayed_write)
    monkeypatch.setattr(ReportSources, "verify", delayed_verify)
    app, _ = populated_app(tmp_path)
    try:
        report = app.exportController.measurementReport
        draw_length(app.workspaceController.activeViewport)
        target = tmp_path / "existing.csv"
        target.write_bytes(b"original")
        assert report.export_to(target)
        wait_until(entered.is_set, timeout=10000)
        report.cancel()
        release.set()
        wait_until(lambda: not report.busy, timeout=10000)
        assert not blocked.is_set(), "GUI cancellation waited for the worker's disk access"
        assert not report.isError and not list(tmp_path.glob(".isotome-*"))
        if stage == "committed":
            assert report.resultPath == str(target)
            assert len(list(csv.DictReader(target.read_text("utf-8-sig").splitlines()))) == 1
        else:
            assert not report.resultPath and target.read_bytes() == b"original"
    finally:
        release.set()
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


@pytest.mark.parametrize("case", [
    "existing-backup", "timer-in-picker", "later-edit", "backup-failure",
    "target-replaced", "source-replaced", "cancel",
])
def test_save_as_during_automatic_recovery(qt_app, tmp_path, monkeypatch, case):
    from voxplane.core import workspace_document as manifest
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.ui.controller import workspace_document_controller as module

    app, record = populated_app(tmp_path, settings_path=tmp_path / "display.json")
    doc = app.workspaceDocumentController
    doc._autosave.stop()
    target = tmp_path / "chosen.voxworkspace"
    recovery = Path(doc.recoveryPath)
    entered, release = Event(), Event()
    write, digest = module.atomic_write, manifest.file_digest
    hashes = []

    def slow_write(path, *args, **kwargs):
        if Path(path) == recovery:
            entered.set()
            assert release.wait(15)
            if case == "backup-failure":
                raise OSError("cannot write recovery copy")
        return write(path, *args, **kwargs)

    def count_hashes(stream, *args, **kwargs):
        hashes.append(Path(stream.name))
        return digest(stream, *args, **kwargs)

    def tick():
        doc._autosave.timeout.emit()
        assert entered.wait(5) and doc.busy

    def choose(*args):
        if case != "existing-backup":
            tick()
        return ("" if case == "cancel" else str(target)), ""

    monkeypatch.setattr(module, "atomic_write", slow_write)
    monkeypatch.setattr(manifest, "file_digest", count_hashes)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    try:
        # The synthetic tab helper reads metadata directly. Use the same file
        # revisions as a real folder import for both snapshots.
        scan = next(DicomFolderScanner().scan_files(
            [i.path for i in record.instances], folder=tmp_path, can_publish=lambda: False))
        assert all(i.source_revision is not None for i in scan.series[0].instances)
        app._series_catalog.update(scan)
        if case == "existing-backup":
            tick()
        doc.setSidebarLayout(274, False)
        if case == "cancel":
            assert not doc.saveAs()
            release.set()
            wait_until(lambda: not doc.busy)
            assert recovery.is_file() and doc.dirty
            assert not target.exists() and not doc.path
            return
        assert doc.saveAs()
        assert doc.busy and not target.exists()
        assert not doc.save_to(tmp_path / "duplicate.voxworkspace")
        if case == "later-edit":
            doc.setSidebarLayout(312, True)
        elif case == "target-replaced":
            target.write_bytes(b"newer file")
        elif case == "source-replaced":
            assert hashes[0].parent == tmp_path
            hashes[0].write_bytes(b"changed source")
        release.set()
        wait_until(lambda: not doc.busy, timeout=10000)
        if case in ("target-replaced", "source-replaced"):
            assert doc.isError and doc.dirty and not doc.path
            if case == "target-replaced":
                assert doc.saveConflict and target.read_bytes() == b"newer file"
            else:
                assert not target.exists()
            return
        assert doc.path == str(target) and not doc.isError, doc.message
        assert doc.dirty == (case == "later-edit")
        assert manifest.read_document(target)["sidebarLayout"] == {"width": 274, "collapsed": False}
        if case == "backup-failure":
            assert doc.recoveryState == "error" and not recovery.exists()
        else:
            assert len(hashes) == len(set(hashes)) == 3
            assert recovery.is_file()
    finally:
        release.set()
        app.shutdown()


@pytest.mark.parametrize("action", ["new", "open"])
def test_failed_recovery_before_save_picker_returns(qt_app, tmp_path, monkeypatch, action):
    from voxplane.ui.controller import workspace_document_controller as module

    previous = tmp_path / "other.voxworkspace"
    if action == "open":
        root = tmp_path / "other"
        root.mkdir()
        source_app, _ = populated_app(root, settings_path=root / "display.json")
        try:
            source_doc = source_app.workspaceDocumentController
            assert source_doc.save_to(previous)
            wait_until(lambda: not source_doc.busy, timeout=10000)
            assert previous.is_file() and not source_doc.isError
        finally:
            source_app.shutdown()

    app, _ = populated_app(tmp_path, settings_path=tmp_path / "display.json")
    doc = app.workspaceDocumentController
    doc._autosave.stop()
    target = tmp_path / "chosen.voxworkspace"
    recovery, write = Path(doc.recoveryPath), module.atomic_write

    def fail_backup(path, *args, **kwargs):
        if Path(path) == recovery:
            raise OSError("cannot write recovery copy")
        return write(path, *args, **kwargs)

    def choose(*args):
        doc._autosave.timeout.emit()
        wait_until(lambda: not doc.busy, timeout=10000)
        assert doc.recoveryState == "error" and doc.dirty
        return str(target), ""

    monkeypatch.setattr(module, "atomic_write", fail_backup)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    try:
        doc.mark_dirty()
        assert doc.hasContent and not doc.path
        if action == "new":
            monkeypatch.setattr(doc, "_ask_new_workspace", lambda: QMessageBox.Save)
            assert not doc.newWorkspace()
        else:
            monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Save)
            monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(previous), ""))
            doc.open()
        wait_until(lambda: not doc.busy, timeout=10000)
        assert target.is_file() and not doc.dirty and not doc.isError
        if action == "new":
            assert not doc.hasContent and not doc.path
        else:
            assert doc.hasContent and doc.path == str(previous)
    finally:
        app.shutdown()


@pytest.mark.parametrize("action", ["new", "open", "exit"])
def test_another_save_inside_cancelled_picker_cannot_confirm_a_workspace_change(
        qt_app, tmp_path, monkeypatch, action):
    from PySide6.QtCore import QCoreApplication

    app, _ = populated_app(tmp_path, settings_path=tmp_path / "display.json")
    doc = app.workspaceDocumentController
    doc._autosave.stop()
    tab = app.workspaceController.activeTab
    saved = tmp_path / "separate.voxworkspace"
    quits = []

    def cancel(*args):
        # A file dialog can process unrelated events before a path is chosen.
        assert doc.save_to(saved)
        wait_until(lambda: not doc.busy, timeout=10000)
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", cancel)
    monkeypatch.setattr(QCoreApplication, "quit", lambda: quits.append(True))
    try:
        doc.mark_dirty()
        if action == "new":
            monkeypatch.setattr(doc, "_ask_new_workspace", lambda: QMessageBox.Save)
            assert not doc.newWorkspace()
        elif action == "open":
            monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Save)
            monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(saved), ""))
            doc.open()
        else:
            monkeypatch.setattr(doc, "_ask_exit_behavior", lambda: ("save", True))
            assert not doc.requestClose()
        assert not quits and not doc._quit_approved
        assert app.settingsController.section("workspace")["exitBehavior"] == "ask"
        assert doc.path == str(saved) and saved.is_file() and not doc.isError
        assert app.workspaceController.activeTab is tab
    finally:
        app.shutdown()


@pytest.mark.parametrize("action", ["new", "exit", "open", "recent", "cancel"])
def test_recovery_tick_during_workspace_replacement(qt_app, tmp_path, monkeypatch, action):
    app, _ = populated_app(tmp_path, settings_path=tmp_path / "display.json")
    doc = app.workspaceDocumentController
    doc._autosave.stop()
    previous = tmp_path / "other.voxworkspace"
    original = doc._submit
    intercepted = []

    def hold_writes(task, kind):
        if kind == "save":
            intercepted.append(task)
        else:
            original(task, kind)

    def tick(answer):
        doc._autosave.timeout.emit()
        return answer

    try:
        if action in ("open", "recent"):
            assert doc.save_to(previous)
            wait_until(lambda: not doc.busy, timeout=10000)
            assert not doc.isError
            draw_length(app.workspaceController.activeViewport)
        doc.mark_dirty()
        assert doc.hasContent and doc.recoveryState == "pending"
        monkeypatch.setattr(doc, "_submit", hold_writes)
        if action in ("new", "cancel"):
            answer = QMessageBox.Cancel if action == "cancel" else QMessageBox.Discard
            monkeypatch.setattr(doc, "_ask_new_workspace", lambda: tick(answer))
            assert doc.newWorkspace() == (action == "new")
            assert doc.hasContent == (action == "cancel")
        elif action == "exit":
            monkeypatch.setattr(doc, "_ask_exit_behavior", lambda: tick(("discard", False)))
            assert doc.requestClose()
        else:
            monkeypatch.setattr(QMessageBox, "question", lambda *args: tick(QMessageBox.Discard))
            if action == "open":
                monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: tick((str(previous), "")))
                doc.open()
            else:
                assert doc.openRecent(str(previous))
            assert not intercepted
            wait_until(lambda: not doc.busy, timeout=10000)
            assert not intercepted
            assert doc.path == str(previous) and not doc.isError
            assert len(app.workspaceController.tabs) == 1
            assert not app.workspaceController.activeViewport._measure_controller._measurements
        assert not intercepted
        if action == "cancel":
            monkeypatch.setattr(doc, "_submit", original)
            doc._autosave.timeout.emit()
            wait_until(lambda: not doc.busy, timeout=10000)
            assert doc.recoveryState == "saved" and doc.dirty
    finally:
        app.shutdown()
