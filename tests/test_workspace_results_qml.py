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
