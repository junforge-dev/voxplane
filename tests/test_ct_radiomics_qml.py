"""Exercise the MPR panel, native CT worker, CSV and workspace restoration."""
import csv
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QObject, QPointF, QRect

from test_dicom_tags import qt_app, wait_until
from test_pet_fusion import paired_series
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, descendants, find
from voxplane.core.segmentation_masks import mask_record
from voxplane.core.workspace_document import read_document
from voxplane.infrastructure import managed_ai


@pytest.fixture
def mpr_scene(sidebar_scene):
    window, app, records, warnings = sidebar_scene
    window.resize(1280, 800)
    app.languageController.selectLanguage("en-US")
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT radiomics", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    click(window, find(window, "primaryTool-segmentation"))
    return window, app, ws.activeTab, warnings


def open_analysis(window):
    click(window, find(window, "ctAiOpen_radiomics"))
    return find(window, "ctRadiomicsPanel")


def add_mask(tab, offset, name):
    volume = tab.activeViewport._voi_volume
    record, result = mask_record(volume, np.ones((3, 6, 8), dtype=bool), offset, name=name)
    tab.voiController.add_masks([record], {record["id"]: result})
    return record


def test_confirm_selected_mask_resets_after_switch_or_reopen(mpr_scene):
    window, app, tab, warnings = mpr_scene
    dialog = open_analysis(window)
    confirm, run = find(window, "ctAiConfirmMask"), find(window, "ctAiAnalyze")
    assert not confirm.isEnabled() and not run.isEnabled()
    tab.voiController.newSegment()
    assert not confirm.isEnabled() and not run.isEnabled()
    volume = tab.activeViewport._voi_volume
    thin, evaluation = mask_record(volume, np.ones((1, 6, 8), dtype=bool), (0, 42, 39), name="One slice")
    tab.voiController.add_masks([thin], {thin["id"]: evaluation})
    assert not confirm.isEnabled() and not run.isEnabled()
    assert any(i.isVisible() and "adjacent slices" in (i.property("text") or "")
               for i in descendants(dialog))
    first = add_mask(tab, (0, 42, 39), "Left target")
    assert confirm.isEnabled() and first["name"] in [i.property("text") for i in descendants(dialog)]
    click(window, confirm)
    assert confirm.property("checked")
    organs = app.localSegmentationController
    previous_state = organs._state
    try:
        organs._state = "running"
        organs.changed.emit()
        assert not run.isEnabled()
        assert find(window, "ctAnalysisStatus").property("text") == "Wait for the current analysis to finish or cancel it."
    finally:
        organs._state = previous_state
        organs.changed.emit()
    assert run.isEnabled()
    second = add_mask(tab, (0, 48, 51), "Right target")
    assert not confirm.property("checked") and not run.isEnabled()
    assert second["name"] in [i.property("text") for i in descendants(dialog)]
    click(window, confirm)
    click(window, find(window, "ctAiBackToMask"))
    open_analysis(window)
    assert not find(window, "ctAiConfirmMask").property("checked") and not find(window, "ctAiAnalyze").isEnabled()
    assert not app.ctAnalysisController.resultFor(tab, "radiomics")
    assert not warnings, warnings


@pytest.mark.parametrize("modality", ["MR", "PT"])
def test_non_ct_single_series_mpr_has_no_radiomics_entry(sidebar_scene, paired_series, modality, tmp_path):
    from voxplane.model import DicomFolderScanSnapshot
    from test_mr import write_mr_series

    window, app, _, warnings = sidebar_scene
    series = paired_series[2] if modality == "PT" else write_mr_series(tmp_path, count=3)
    count = len(series.instances)
    snapshot = DicomFolderScanSnapshot(tmp_path, count, count, 0, [series])
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    window.resize(1280, 800)
    ws = app.workspaceController
    ws.createTab(series.series_instance_uid, modality, "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    click(window, find(window, "primaryTool-segmentation"))
    tab = ws.activeTab
    volume = tab.activeViewport._voi_volume
    record, evaluation = mask_record(volume, np.ones((2, 2, 2), bool), (0, 0, 0), name="Visible mask")
    tab.voiController.add_masks([record], {record["id"]: evaluation})
    editor = find(window, "mprVoiPanel")
    assert tab.voiController.selectedId == record["id"]
    assert not app.ctAnalysisController.supportsAnalysis(tab)
    assert not any(i.isVisible() and i.objectName() == "ctAiOpen_radiomics" for i in descendants(editor))
    assert not warnings, warnings


def test_restored_renal_runs_notify_with_consistent_masks_and_stay_clean(mpr_scene, tmp_path):
    from voxplane.core.ct_analysis_state import group_key

    _, app, tab, warnings = mpr_scene
    voi = tab.voiController
    volume = tab.activeViewport._voi_volume
    reports = []
    records, evaluations = [], {}
    for run in ("older", "newer"):
        record, result = mask_record(volume, np.ones((2, 2, 2), bool), (0, 45, 40),
                                     name=run, analysis_run_id=run)
        records.append(record)
        evaluations[record["id"]] = result
        reports.append(dict(runId=run, batchId=run, model="total", version="2.18.0",
                            series=volume.series_uid, phase=None, fingerprint=volume.fingerprint,
                            completed=run, lesions=[]))
    tab._ct_analysis = {group_key(volume, None): dict(runs={"renalCysts": reports})}
    voi.add_masks(records, evaluations, select_first=False)
    voi.select(records[0]["id"])
    ctrl = app.ctAnalysisController
    manager = app.workspaceDocumentController
    path = tmp_path / "renal.voxworkspace"
    tab.historyController.capture()
    assert manager.save_to(path)
    wait_until(lambda: not manager.busy)
    assert not manager.dirty and not manager.isError, manager.message
    tab.historyController.capture()
    undo_depth = len(tab.historyController._undo)
    voi.toggleVisible(records[1]["id"])
    assert manager.dirty and voi.selectedId == records[1]["id"]
    tab.historyController.capture()
    assert len(tab.historyController._undo) == undo_depth

    observed = []
    workspace = app.workspaceController
    def watch_restored():
        restored = workspace.activeTab
        if restored is not None and restored is not tab and restored.voiController is not None:
            target = restored.voiController
            def observe():
                if target.items:
                    observed.append([r["id"] for r in target.items if r["visible"]])
            target.itemsChanged.connect(observe)
    workspace.activeTabChanged.connect(watch_restored)
    revision = ctrl.revision
    assert manager.restore_from(path)
    wait_until(lambda: not manager.busy and not manager.restoring, timeout=15000)
    assert not manager.isError and not manager.dirty, manager.message
    assert observed and all(ids == [records[0]["id"]] for ids in observed)
    restored = workspace.activeTab
    assert ctrl.revision > revision and ctrl.resultFor(restored, "renalCysts")["runId"] == "older"
    assert restored.voiController.selectedId == records[0]["id"]
    assert ctrl.hasVolumetricMask(restored)
    assert not warnings, warnings


def test_open_table_from_compact_tools_on_small_screen(mpr_scene, monkeypatch):
    window, app, tab, warnings = mpr_scene
    geometry = app.windowManager._window_geometry["main"]
    desktop = QRect(geometry.client_area())
    desktop.setWidth(800)
    desktop.setHeight(600)
    monkeypatch.setattr(geometry, "client_area", lambda: desktop)
    geometry.fit()
    sidebar = find(window, "rightPanel")
    wait_until(lambda: sidebar.property("collapsed"))
    click(window, find(window, "compactTool-segmentation"))
    popup = window.findChild(QObject, "compactVolumePanel")
    wait_until(lambda: popup.property("opened"))
    editor = popup.findChild(QObject, "mprVoiPanel")
    button = find(editor.window(), "ctAiOpen_radiomics")
    click(button.window(), button)
    report = find(window, "ctRadiomicsPanel")
    corner = report.mapToScene(QPointF(report.width(), report.height()))
    assert corner.x() <= window.width() and corner.y() <= window.height()
    reading = find(window, "workspaceLoader")
    assert reading.mapToScene(QPointF(reading.width(), 0)).x() <= report.mapToScene(QPointF()).x()
    click(window, find(window, "ctAiBackToMask"))
    wait_until(lambda: popup.property("opened"))
    assert sidebar.property("collapsed")
    editor = popup.findChild(QObject, "mprVoiPanel")
    close_button = find(editor.window(), "compactVolumePanelClose")
    click(close_button.window(), close_button)
    click(window, find(window, "ctAiOpen"))
    ai = find(window, "ctTaskPanel")
    wait_until(lambda: not sidebar.property("collapsed"))
    corner = ai.mapToScene(QPointF(ai.width(), ai.height()))
    assert corner.x() <= window.width() and corner.y() <= window.height()
    assert reading.mapToScene(QPointF(reading.width(), 0)).x() <= ai.mapToScene(QPointF()).x()
    assert find(window, "ctAiEnable").isVisible()
    assert not popup.property("visible")
    assert not warnings, warnings


def export_button(dialog):
    return next(i for i in descendants(dialog)
                if i.isVisible() and i.property("text") == "Export CSV" and i.metaObject().indexOfSignal("clicked()") >= 0)


def test_real_radiomics_from_panel_csv_and_saved_workspace(mpr_scene, monkeypatch, tmp_path):
    window, app, tab, warnings = mpr_scene
    python = os.environ.get("VOXPLANE_RADIOMICS_PYTHON")
    root = os.environ.get("VOXPLANE_RADIOMICS_MANAGED_ROOT")
    cold_install = os.environ.get("VOXPLANE_TEST_AI_DOWNLOAD") == "1"
    if cold_install:
        app.ctAnalysisController.root = tmp_path / "new managed environment"
        assert managed_ai.status("radiomics", root=app.ctAnalysisController.root) == "available"
    elif root:
        assert managed_ai.status("radiomics", root=root) == "ready"
        app.ctAnalysisController.root = Path(root)
    elif python:
        # A standalone test interpreter can exercise the same UI and worker.
        monkeypatch.setattr(managed_ai, "install", lambda *a, **kw: SimpleNamespace(python=Path(python), env={}))
        monkeypatch.setattr(managed_ai, "status", lambda *a, **kw: "ready")
    else:
        pytest.skip("Set VOXPLANE_RADIOMICS_MANAGED_ROOT or VOXPLANE_RADIOMICS_PYTHON")
    record = add_mask(tab, (0, 42, 39), "Reference target")
    volume = tab.activeViewport._voi_volume
    dialog = open_analysis(window)
    confirm, run = find(window, "ctAiConfirmMask"), find(window, "ctAiAnalyze")
    assert record["name"] in [i.property("text") for i in descendants(dialog)] and not run.isEnabled()
    click(window, confirm)
    assert confirm.property("checked") and run.isEnabled()
    if cold_install:
        assert run.property("text") == "Install and analyze"
    click(window, run)
    controller = app.ctAnalysisController
    wait_until(lambda: not controller.activeTool, timeout=600000 if cold_install else 60000)
    result = controller.resultFor(tab, "radiomics")
    assert result and not result["stale"], controller.statusMessage
    assert controller.statusMessage == "Analysis complete"
    assert result["source"]["segmentation_id"] == record["id"]
    rows = find(window, "ctAnalysisRows")
    assert rows.property("count") == 14
    expected_volume = record["mask"].sum() * abs(np.linalg.det(volume.geometry.voxel_to_patient[:3, :3]))
    features = {row["name"]: row["value"] for row in result["features"]}
    assert features["original_shape_VoxelVolume"] == pytest.approx(expected_volume)
    row_text = [i.property("text") for i in descendants(rows) if i.isVisible()]
    assert "Voxel volume" in row_text and not any(str(t).startswith("original_") for t in row_text)
    assert any(isinstance(label, str) and label.endswith("mm³") for label in row_text)
    assert window.grabWindow().save(str(tmp_path / "mpr-radiomics.png"))

    csv_path = tmp_path / "result.csv"
    monkeypatch.setattr("voxplane.ui.controller.ct_analysis_controller.QFileDialog.getSaveFileName",
                        lambda *a: (str(csv_path), "CSV (*.csv)"))
    click(window, export_button(dialog))
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        exported = list(csv.DictReader(stream))
    assert len(exported) == len(features)
    assert all(row["segmentation_id"] == record["id"] for row in exported)
    assert float(next(row["value"] for row in exported if row["name"] == "original_shape_VoxelVolume")) == pytest.approx(expected_volume)

    click(window, find(window, "ctAiBackToMask"))
    manager = app.workspaceDocumentController
    path = tmp_path / "radiomics.voxworkspace"
    assert manager.save_to(path)
    wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    assert read_document(path)["tabs"][0]["ctAnalysis"]
    assert manager.restore_from(path)
    wait_until(lambda: not manager.busy and not manager.restoring, timeout=15000)
    assert not manager.isError, manager.message
    restored = app.workspaceController.activeTab
    wait_until(lambda: bool(controller.resultFor(restored, "radiomics")))
    assert controller.resultFor(restored, "radiomics") == result

    # An ordinary brush edit retains the segment identity but changes its voxels.
    voi = restored.voiController
    view = restored.activeViewport
    voi.setEditMode("paint")
    voi.setBrushRelative(False)
    voi.setBrushDiameter(4)
    voi.begin(view, 48, 55, .1)
    voi.finish(view, 48, 55)
    assert voi.selectedId == record["id"] and controller.resultFor(restored, "radiomics")["stale"]
    updated_dialog = open_analysis(window)
    assert not export_button(updated_dialog).isEnabled()
    click(window, find(window, "ctAiConfirmMask"))
    click(window, find(window, "ctAiAnalyze"))
    wait_until(lambda: not controller.activeTool, timeout=60000)
    revised = controller.resultFor(restored, "radiomics")
    assert not revised["stale"] and revised["source"]["mask_sha256"] != result["source"]["mask_sha256"]
    assert export_button(updated_dialog).isEnabled()
    assert not warnings, warnings
