import csv
from pathlib import Path
import pytest

from PySide6.QtCore import Qt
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
    click(window, find(window, "workspaceResultTitle-" + key))
    assert ctrl.selectedIds == [key]
    click(window, find(window, "workspaceResultDetails-" + key))
    assert ctrl.selectedIds == [key]
    click(window, find(window, "workspaceResultDetails-" + key))
    click(window, find(window, "workspaceResultStatus-" + key))
    assert not ctrl.selectedIds
    QTest.keyClick(window, Qt.Key_Space)
    assert ctrl.selectedIds == [key] and not ws.activeTab.playing
    QTest.keyClick(window, Qt.Key_Space)
    assert not ctrl.selectedIds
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


@pytest.mark.parametrize("language", ["zh-CN", "en-US", "pt-BR"])
def test_unknown_studies_are_separate_in_the_dialog_and_block_a_combined_pdf(sidebar_scene, tmp_path, language):
    from dataclasses import replace
    from voxplane.model import DicomFolderScanSnapshot

    window, app, originals, warnings = sidebar_scene
    app.languageController.selectLanguage(language)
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
    QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
    # In English, the ComboBox can mistake the shortcut for a search for
    # "All open tabs" before the dialog gets to select the filtered rows.
    assert scope.property("currentIndex") == 3
    assert len(ctrl.selectedIds) == 2
    series = find(window, "workspaceResultsSeries")
    series.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_End)
    wait_until(lambda: series.property("currentIndex") == 2)
    remaining, = (r for r in ctrl.rows if r["series"] == series.property("currentText"))
    assert ctrl.selectedIds == [remaining["key"]]
    QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
    assert series.property("currentIndex") == 2
    assert ctrl.selectedIds == [remaining["key"]]
    QTest.keyClick(window, Qt.Key_Home)
    assert len(ctrl.selectedIds) == 1
    click(window, scope)
    popup = next(obj for obj in scope.children() if obj.inherits("QQuickPopup"))
    wait_until(lambda: popup.property("opened"))
    QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
    assert popup.property("visible") and ctrl.selectedIds == [remaining["key"]]
    QTest.keyClick(window, Qt.Key_Escape)
    wait_until(lambda: not popup.property("visible"))
    assert scope.property("currentIndex") == 3 and len(ctrl.rows) == 2
    for name in ("workspaceResultsKind", "workspaceResultsStatus"):
        choice = find(window, name)
        choice.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_End)
        wait_until(lambda: choice.property("currentIndex") == 1)
        QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
        assert choice.property("currentIndex") == 1
        QTest.keyClick(window, Qt.Key_Home)
        assert choice.property("currentIndex") == 0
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
    filename = "mixed-patient.png" if language == "zh-CN" else f"mixed-patient-{language}.png"
    assert window.grabWindow().save(str(root / filename))
    click(window, find(window, "workspaceResultTitle-" + ctrl.selectedIds[0]))
    assert len(ctrl.selectedIds) == 1
    assert feedback.property("text") == localize(message("inventory.privacy"))
    click(window, find(window, "workspaceResultsPreview"))
    wait_until(lambda: not ctrl.report.busy)
    assert not ctrl.error and ctrl.report.previewController.ready
    assert find(window, "workspaceResultPreviewPages").isVisible()
    QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
    assert len(ctrl.selectedIds) == 1
    assert not warnings, warnings


def test_empty_study_can_expand_to_the_saved_results(sidebar_scene):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    draw_length(ws.activeViewport)
    assert ws.closeTab(ws.activeTabId)
    ws.createTab(records[-1].series_instance_uid, "CT", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    click(window, find(window, "openWorkspaceResults"))
    assert not app.workspaceResults.rows
    assert find(window, "workspaceResultsEmpty").property("text")
    click(window, find(window, "workspaceResultsExpandScope"))
    assert find(window, "workspaceResultsScope").property("currentIndex") == 3
    row, = app.workspaceResults.rows
    assert row["closed"] and not app.workspaceResults.selectedIds
    assert find(window, "workspaceResultTitle-" + row["key"]).isVisible()
    assert not warnings, warnings
