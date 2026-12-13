"""Opt-in desktop/model acceptance using public CT data and a private runtime root."""
import csv
import json
import os
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtTest import QTest

from test_bulk_import import dismiss_import_result
from test_dicom_tags import qt_app, wait_until
from test_mpr_voi_qml import _owner
from test_pacs_qml import scene
from test_tag_qml import click, descendants, find
from voxplane.core.workspace_document import read_document


def activate(window, name):
    item = find(window, name)
    scroll = next((obj for obj in descendants(window.contentItem())
                   if obj.objectName() == "ctAiTaskScroll" and obj.isVisible()), None)
    if scroll and scroll.isAncestorOf(item):
        point = item.mapToItem(scroll, QPointF())
        if point.y() < 0 or point.y() + item.height() > scroll.height():
            y = scroll.property("contentY") + point.y() - scroll.height()/2
            limit = max(0, scroll.property("contentHeight") - scroll.height())
            scroll.setProperty("contentY", min(limit, max(0, y)))
    click(window, item)


def show_renal_results(window, ai):
    selector = find(window, "ctAiResultsTask")
    selector.forceActiveFocus()
    index = next(i for i, task in enumerate(ai.taskCatalog) if task["id"] == "renalCysts")
    QTest.keyClick(window, Qt.Key_Home)
    for _ in range(index):
        QTest.keyClick(window, Qt.Key_Down)


def test_local_multitask_review_and_reopen(scene, tmp_path, monkeypatch):
    source = os.environ.get("VOXPLANE_MULTI_CT_DICOM")
    root = os.environ.get("VOXPLANE_MULTI_AI_ROOT")
    if not source or not root:
        pytest.skip("Set VOXPLANE_MULTI_CT_DICOM and VOXPLANE_MULTI_AI_ROOT for real local models")
    tasks = os.environ.get("VOXPLANE_MULTI_TASKS", "nodules,renalCysts").split(",")
    window, app, warnings = scene
    window.resize(1440, 900)
    app.languageController.selectLanguage("zh-CN")
    ai = app.ctAnalysisController
    ai.root = Path(root)
    monkeypatch.setattr("voxplane.ui.controller.panel_controller.select_import_paths", lambda *args: [source])
    activate(window, "sidebarOpenFolder")
    panel = app.panelController
    wait_until(lambda: not panel.scanning and bool(panel.activeSeriesUid), timeout=120000)
    assert not panel.importError, panel.statusMessage
    dismiss_import_result(window, panel)
    activate(window, "openView-mpr")
    ws = app.workspaceController
    wait_until(lambda: ws.activeTabType == "mpr" and ws.activeLoadState.status == "ready", timeout=120000)
    tab = ws.activeTab
    if os.environ.get("VOXPLANE_MULTI_COMPACT") == "1":
        geometry = app.windowManager._window_geometry["main"]
        desktop = QRect(geometry.client_area())
        desktop.setWidth(800)
        desktop.setHeight(600)
        monkeypatch.setattr(geometry, "client_area", lambda: desktop)
        geometry.fit()
        wait_until(lambda: find(window, "rightPanel").property("collapsed"))
    activate(window, "ctAiOpen")
    sidebar = find(window, "ctTaskPanel")
    reading = find(window, "workspaceLoader")
    assert reading.mapToScene(QPointF(reading.width(), 0)).x() <= sidebar.mapToScene(QPointF()).x()
    assert not app.settingsController.section("services")["aiEnabled"]
    activate(window, "ctAiEnable")
    assert find(window, "ctAiSource").property("text") == ai.sourceTitle(tab)
    assert not ai.activeTool
    for task in tasks:
        activate(window, "ctAiTask_" + task)
    assert window.grabWindow().save(str(tmp_path / "tasks.png"))
    activate(window, "ctAiAnalyze")
    wait_until(lambda: not ai.activeTool, timeout=1200000)
    states = ai.taskStates(tab)
    assert all(states[t]["state"] == "completed" for t in tasks), states
    reports = {task: ai.resultFor(tab, task) for task in tasks}
    assert len({report["batchId"] for report in reports.values()}) == 1
    assert len({(r["fingerprint"], r["series"], r["phase"]) for r in reports.values()}) == 1
    (tmp_path / "results.json").write_text(json.dumps(reports, indent=2))
    assert window.grabWindow().save(str(tmp_path / "completed.png"))
    if os.environ.get("VOXPLANE_MULTI_REQUIRE_CYSTS") == "1":
        assert reports["renalCysts"]["lesions"], "Expected renal cysts in the positive fixture"
    lesions = reports.get("renalCysts", {}).get("lesions", [])
    edited_mask = None
    if lesions:
        show_renal_results(window, ai)
        review = find(window, "ctAiReview")
        review.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Down)
        assert ai.resultFor(tab, "renalCysts")["lesions"][0]["review"] == "accepted"
        activate(window, "ctAiLocate")
        center = np.asarray(lesions[0]["center_lps_mm"])
        views = [v for v in tab.viewports_by_id.values() if v.viewportType in ("axial", "sagittal", "coronal")]
        def centered():
            planes = [v._plane_geometry for v in views]
            return all(g and abs(np.dot(center - g.image_origin_patient, g.navigation_direction_patient)) < .001
                       for g in planes)
        wait_until(centered, timeout=10000)
        np.testing.assert_allclose(tab._target_mpr_state.frame.center_patient, center)
        assert window.grabWindow().save(str(tmp_path / "renal-location.png"))
        activate(window, "ctAiLesionRadiomics")
        activate(window, "ctAiConfirmMask")
        activate(window, "ctAiAnalyze")
        wait_until(lambda: not ai.activeTool, timeout=600000)
        assert len(ai.resultFor(tab, "radiomics")["features"]) == 14
        csv_path = tmp_path / "renal.csv"
        monkeypatch.setattr("voxplane.ui.controller.ct_analysis_controller.QFileDialog.getSaveFileName",
                            lambda *args: (str(csv_path), ""))
        activate(window, "ctAiExportCsv")
        with csv_path.open(encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 14 and all(r["segmentation_id"] == lesions[0]["id"] for r in rows)
        assert window.grabWindow().save(str(tmp_path / "renal-radiomics.png"))
        if os.environ.get("VOXPLANE_MULTI_EDIT") == "1":
            activate(window, "ctAiBackToMask")
            activate(window, "ctAiOpen")
            show_renal_results(window, ai)
            activate(window, "ctAiEditCandidate")
            editor = find(window, "segmentationEditMode")
            editor.forceActiveFocus()
            QTest.keyClick(window, Qt.Key_Down)
            voi = tab.voiController
            assert voi.editMode == "erase" and voi.selectedId == lesions[0]["id"]
            before = np.count_nonzero(voi._record()["mask"])
            axial = next(v for v in views if v.viewportType == "axial")
            pixel = next(i for i in descendants(window.contentItem())
                         if i.objectName() == "dicomPixelLayer" and _owner(i) is axial)
            g = axial._plane_geometry
            delta = center - g.image_origin_patient
            col = np.dot(delta, g.column_direction_patient) / g.column_spacing + .5
            row = np.dot(delta, g.row_direction_patient) / g.row_spacing + .5
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pixel.mapToScene(QPointF(col, row)).toPoint())
            wait_until(lambda: 0 < np.count_nonzero(voi._record()["mask"]) < before)
            edited_mask = voi._record()["mask"].copy()
            assert ai.resultFor(tab, "radiomics")["stale"]
    doc = app.workspaceDocumentController
    path = tmp_path / "multi.voxworkspace"
    assert doc.save_to(path)
    wait_until(lambda: not doc.busy, timeout=120000)
    assert not doc.isError and read_document(path)["tabs"][0]["ctAnalysis"]
    app.settingsController.setValue("services", "aiEnabled", False)
    assert doc.restore_from(path)
    wait_until(lambda: not doc.busy and not doc.restoring and ws.activeLoadState.status == "ready", timeout=120000)
    for task in tasks:
        assert ai.resultFor(ws.activeTab, task)["runId"] == reports[task]["runId"]
    if os.environ.get("VOXPLANE_MULTI_RERUN") == "1":
        tab = ws.activeTab
        activate(window, "ctAiOpen")
        activate(window, "ctAiEnable")
        task = tasks[-1]
        activate(window, "ctAiTask_" + task)
        activate(window, "ctAiAnalyze")
        wait_until(lambda: len(ai.runsFor(tab, task)) == 2 and not ai.activeTool, timeout=1200000)
        assert ai.resultFor(tab, task)["runId"] != reports[task]["runId"]
        runs = find(window, "ctAiRuns")
        runs.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Down)
        assert ai.resultFor(tab, task)["runId"] == reports[task]["runId"]
        if lesions:
            assert ai.resultFor(tab, "renalCysts")["lesions"][0]["review"] == "accepted"
        if edited_mask is not None:
            old = next(r for r in tab.voiController.records if r["id"] == lesions[0]["id"])
            np.testing.assert_array_equal(old["mask"], edited_mask)
        for other in tasks[:-1]:
            assert ai.resultFor(tab, other) == reports[other]
    assert not warnings, warnings
