"""A real modal-to-modal handoff from workspace results to the CT queue."""
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find
from test_workspace_persistence import draw_length
from voxplane.core.segmentation_masks import mask_record
from voxplane.i18n.widgets import QFileDialog


@pytest.mark.parametrize("locale,theme,width", [
    ("zh-CN", "dark", 1280), ("en-US", "light", 760), ("pt-BR", "graphite", 760)])
def test_batch_button_opens_usable_preview(sidebar_scene, tmp_path, monkeypatch, locale, theme, width):
    window, app, records, warnings = sidebar_scene
    app.languageController.selectLanguage(locale)
    app.settingsController.setValue("appearance", "theme", theme)
    window.setMinimumWidth(width)
    window.setMinimumHeight(680)
    window.resize(width, 720)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    record, evaluation = mask_record(ws.activeViewport._voi_volume, np.ones((3, 12, 9), dtype=bool),
                                     (0, 31, 38), name="ROI 1")
    ws.activeTab.voiController.add_masks([record], {record["id"]: evaluation})
    click(window, find(window, "openWorkspaceResults"))
    row, = app.workspaceResults.rows
    assert not find(window, "workspaceResultsBatch").isEnabled()
    click(window, find(window, "workspaceResultSelect-" + row["key"]))
    assert find(window, "workspaceResultsBatch").isEnabled()
    root = Path("build/integrated-reader")
    root.mkdir(parents=True, exist_ok=True)
    QTest.qWait(90)
    assert window.grabWindow().save(str(root / f"selection-{locale}.png"))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    click(window, find(window, "workspaceResultsBatch"))
    batch = app.ctBatchController
    wait_until(lambda: not batch.busy and batch.stateSnapshot["canCheck"])
    assert batch.stateSnapshot["status"] == "ready"
    assert not find(window, "batchRun").isEnabled()
    assert int(find(window, "batchSample_voxel_count").property("text")) == 324
    click(window, find(window, "batchOutput"))
    wait_until(lambda: batch.stateSnapshot["canRun"])
    assert int(find(window, "batchSample_voxel_count").property("text")) == 324
    QTest.qWait(90)
    assert window.grabWindow().save(str(root / f"preflight-{locale}.png"))
    click(window, find(window, "batchRun"))
    wait_until(lambda: batch.stateSnapshot["status"] == "complete")
    assert batch.stateSnapshot["rows"] == 1
    assert (Path(batch.stateSnapshot["folder"]) / "statistics.csv").is_file()
    assert not warnings, warnings


def test_mixed_results_offer_explicit_ct_only_selection(sidebar_scene):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    series = records[0].series_instance_uid
    ws.createTab(series, "CT", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    draw_length(ws.activeViewport)
    ws.createTab(series, "CT", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    record, evaluation = mask_record(ws.activeViewport._voi_volume, np.ones((3, 12, 9), dtype=bool),
                                     (0, 31, 38), name="ROI 1")
    ws.activeTab.voiController.add_masks([record], {record["id"]: evaluation})
    click(window, find(window, "openWorkspaceResults"))
    ctrl = app.workspaceResults
    click(window, find(window, "workspaceResultsSelectAll"))
    assert len(ctrl.selectedIds) == 2 and not find(window, "workspaceResultsBatch").isEnabled()
    click(window, find(window, "workspaceResultsSelectCT"))
    assert ctrl.selectedIds == [r["key"] for r in ctrl.rows if r["canBatch"]]
    assert find(window, "workspaceResultsBatch").isEnabled()
    assert find(window, "workspaceResultCount").property("text").endswith("1 / 2")
    assert not warnings, warnings
