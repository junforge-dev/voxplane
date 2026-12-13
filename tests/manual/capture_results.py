"""Record the bilingual result workflow from synthetic CTs and actual controls.

From the repository root on a 2x display, use
PYTHONPATH=src:tests .venv/bin/python -m pytest -q tests/manual/capture_results.py
or use QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software QT_SCALE_FACTOR=2.
Only application-owned pixels are captured. Review before copying to docs/screenshots.
"""
import os
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QObject, QPoint, QRectF, Qt
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find
from test_workspace_persistence import draw_length
from voxplane.core.segmentation_masks import mask_record
from voxplane.i18n.widgets import QFileDialog
from voxplane.model import DicomFolderScanSnapshot


@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
def test_record_result_workflow(sidebar_scene, tmp_path, monkeypatch, locale):
    window, app, records, warnings = sidebar_scene
    output = Path(os.getenv("VOXPLANE_CAPTURE_DIR", "build/reader-captures"))
    output.mkdir(parents=True, exist_ok=True)
    app.languageController.selectLanguage(locale)
    app.settingsController.setValue("appearance", "theme", "dark")
    window.setMinimumWidth(1280)
    window.setMinimumHeight(840)
    window.resize(1280, 840)
    ws = app.workspaceController

    def capture(name, dialog=None):
        QTest.mouseMove(window, QPoint(2, 2))
        QTest.qWait(250)
        image = window.grabWindow()
        assert not image.isNull()
        if dialog:
            popup = window.findChild(QObject, dialog)
            assert popup is not None and popup.property("opened")
            dpr = image.width() / window.width()
            rect = QRectF(*(popup.property(key) * dpr for key in ("x", "y", "width", "height")))
            assert image.rect().contains(rect.toRect())
            image = image.copy(rect.toRect())
        assert image.save(str(output / f"{name}-{locale}.png"))

    # Capture the shipped guide and the task-based settings with no loaded identity.
    panel = app.panelController
    panel.reset_workspace_session()
    click(window, find(window, "sidebarSettings"))
    assert ws.activeTabType == "settings"
    find(window, "settingsSearch")
    app.settingsController.selectCategory("appearance")
    capture("settings")
    app.settingsController.selectCategory("input")
    capture("input")
    app.settingsController.selectCategory("ai")
    capture("ai-settings")
    click(window, find(window, "sidebarManual"))
    assert ws.activeTabType == "manual"
    capture("manual")
    snapshot = DicomFolderScanSnapshot(tmp_path, 9, 9, 0, records)
    panel.update_series_session(snapshot)
    panel._update_series_record(snapshot)
    ws.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    draw_length(ws.activeViewport)
    assert ws.closeTab(ws.activeTabId)
    for record in records[:2]:
        ws.createTab(record.series_instance_uid, "CT", "mpr")
        wait_until(lambda: ws.activeLoadState.status == "ready")
        for n, (height, width, y, x) in enumerate([(12, 9, 31, 38), (10, 7, 42, 59)]):
            mask, data = mask_record(ws.activeViewport._voi_volume, np.ones((3, height, width), dtype=bool),
                                     (0, y, x), name=f"ROI {n + 1}")
            ws.activeTab.voiController.add_masks([mask], {mask["id"]: data})
        if record is records[0]:
            assert ws.closeTab(ws.activeTabId)

    click(window, find(window, "openWorkspaceResults"))
    scope = find(window, "workspaceResultsScope")
    scope.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_End)
    results = app.workspaceResults
    wait_until(lambda: len(results.rows) == 5)
    selected = [r for r in results.rows if r["canBatch"]]
    assert len(selected) == 4 and sum(r["closed"] for r in selected) == 2
    capture("review", "workspaceResultsDialog")
    click(window, find(window, "workspaceResultTitle-" + selected[0]["key"]))
    assert results.selectedIds == [selected[0]["key"]]
    capture("pick", "workspaceResultsDialog")
    click(window, find(window, "workspaceResultsSelectCT"))
    assert results.selectedIds == [r["key"] for r in selected]
    assert find(window, "workspaceResultsBatch").isEnabled()
    capture("results", "workspaceResultsDialog")
    click(window, find(window, "workspaceResultsBatch"))
    batch = app.ctBatchController
    wait_until(lambda: batch.stateSnapshot["status"] == "ready")
    assert batch.stateSnapshot["ready"] == 4 and batch.stateSnapshot["workspaceCopy"]
    assert "/" not in find(window, "batchManifestValue").property("text")
    assert not find(window, "batchRun").isEnabled() and not batch.stateSnapshot["output"]
    capture("batch", "ctBatchDialog")

    # Save an actual run in the isolated test directory, never a public screenshot.
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    click(window, find(window, "batchOutput"))
    click(window, find(window, "batchRun"))
    wait_until(lambda: batch.stateSnapshot["status"] == "complete")
    assert batch.stateSnapshot["rows"] == 4 and not batch.stateSnapshot["failures"]
    assert (Path(batch.stateSnapshot["folder"]) / "statistics.csv").is_file()
    assert not warnings, warnings
