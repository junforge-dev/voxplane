"""A real modal-to-modal handoff from workspace results to the CT queue."""
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find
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
    click(window, find(window, "workspaceResultSelect-" + row["key"]))
    root = Path("build/integrated-reader")
    root.mkdir(parents=True, exist_ok=True)
    QTest.qWait(90)
    assert window.grabWindow().save(str(root / f"selection-{locale}.png"))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    click(window, find(window, "workspaceResultsBatch"))
    batch = app.ctBatchController
    wait_until(lambda: not batch.busy and batch.stateSnapshot["canCheck"])
    click(window, find(window, "batchOutput"))
    click(window, find(window, "batchPreflight"))
    wait_until(lambda: batch.stateSnapshot["canRun"])
    assert int(find(window, "batchSample_voxel_count").property("text")) == 324
    QTest.qWait(90)
    assert window.grabWindow().save(str(root / f"preflight-{locale}.png"))
    click(window, find(window, "batchRun"))
    wait_until(lambda: batch.stateSnapshot["status"] == "complete")
    assert batch.stateSnapshot["rows"] == 1
    assert (Path(batch.stateSnapshot["folder"]) / "statistics.csv").is_file()
    assert not warnings, warnings
