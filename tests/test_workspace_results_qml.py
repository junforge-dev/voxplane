import csv
from pathlib import Path
import pytest

from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find
from test_workspace_persistence import draw_length
from voxplane.i18n import localize, message
from voxplane.i18n.widgets import QFileDialog


@pytest.mark.parametrize("language,theme,width", [
    ("en-US", "dark", 1280), ("zh-CN", "light", 740), ("pt-BR", "graphite", 740)])
def test_real_panel_selection_preview_export_locate(sidebar_scene, tmp_path, monkeypatch, language, theme, width):
    window, app, records, warnings = sidebar_scene
    app.languageController.selectLanguage(language)
    app.settingsController.setValue("appearance", "theme", theme)
    window.setProperty("availableWindowWidth", width)
    window.resize(width, 720)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    view = ws.activeViewport
    mid = draw_length(view)
    initial = view.sliceIndex
    target = (initial + 1) % 3
    view.setSliceIndex(target)
    wait_until(lambda: view._frame_meta.slice_index == target and not view.render_pending)
    ctrl = app.workspaceResults
    click(window, find(window, "openWorkspaceResults"))
    assert not warnings, warnings
    assert len(ctrl.rows) == 1
    row, = ctrl.rows
    key = row["key"]
    assert find(window, "workspaceResultTitle-" + key).property("text") == row["title"]
    assert find(window, "workspaceResultStatus-" + key).property("text") == localize(message("inventory.ready"))
    click(window, find(window, "workspaceResultSelect-" + key))
    assert ctrl.selectedIds == [key]
    assert "1 / 1" in find(window, "workspaceResultCount").property("text")
    root = Path("build/workspace-results")
    root.mkdir(parents=True, exist_ok=True)
    assert window.grabWindow().save(str(root / f"{theme}-{width}.png"))
    dest = tmp_path / "data.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(dest), ""))
    click(window, find(window, "workspaceResultsCsv"))
    wait_until(lambda: not ctrl.report.busy)
    assert not ctrl.report.isError, ctrl.report.message
    assert list(csv.DictReader(dest.read_text("utf-8-sig").splitlines()))[0]["result_id"] == key
    click(window, find(window, "workspaceResultsPreview"))
    wait_until(lambda: not ctrl.report.busy)
    assert ctrl.report.previewController.ready, ctrl.report.message
    assert find(window, "workspaceResultPreviewPages").isVisible()
    dest = tmp_path / "data.pdf"
    click(window, find(window, "workspaceResultsSavePdf"))
    assert dest.read_bytes().startswith(b"%PDF")
    click(window, find(window, "openWorkspaceResults"))
    click(window, find(window, "workspaceResultLocate-" + key))
    wait_until(lambda: view.measurementController.selectedMeasurementId == mid and not view.render_pending)
    assert view._frame_meta.slice_index == initial
    QTest.qWait(60)
    assert window.grabWindow().save(str(root / f"{theme}-{width}-located.png"))
    assert not warnings, warnings


def test_unknown_studies_are_separate_in_the_dialog_and_block_a_combined_pdf(sidebar_scene, tmp_path):
    from dataclasses import replace
    from PySide6.QtCore import Qt
    from voxplane.model import DicomFolderScanSnapshot

    window, app, originals, warnings = sidebar_scene
    app.languageController.selectLanguage("zh-CN")
    records = [replace(r, patient_name="Same^Name", patient_id="", study_instance_uid="")
               for r in originals[:2]]
    snapshot = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records)
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    ws = app.workspaceController
    for index, record in enumerate(records):
        ws.createTab(record.series_instance_uid, "CT", "2d")
        wait_until(lambda: ws.activeLoadState.status == "ready")
        draw_length(ws.activeViewport)
        if index == 0:
            assert ws.closeTab(ws.activeTabId)
    ctrl = app.workspaceResults
    click(window, find(window, "openWorkspaceResults"))
    assert len(ctrl.rows) == 1 and not ctrl.rows[0]["closed"]
    assert find(window, "workspaceResultCount").property("text").endswith("0 / 1")
    scope = find(window, "workspaceResultsScope")
    scope.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_End)
    wait_until(lambda: scope.property("currentIndex") == 3 and len(ctrl.rows) == 2)
    assert sum(row["closed"] for row in ctrl.rows) == 1
    click(window, find(window, "workspaceResultsSelectAll"))
    assert find(window, "workspaceResultCount").property("text").endswith("2 / 2")
    click(window, find(window, "workspaceResultsPreview"))
    feedback = find(window, "workspaceResultFeedback")
    assert feedback.property("text") == localize(message("inventory.patient"))
    assert not ctrl.report.previewController.ready and not ctrl.report.busy
    assert find(window, "workspaceResultsCsv").isEnabled()
    root = Path("build/workspace-results")
    root.mkdir(parents=True, exist_ok=True)
    QTest.qWait(60)
    assert window.grabWindow().save(str(root / "mixed-patient.png"))
    assert not warnings, warnings
