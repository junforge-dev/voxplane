"""Review a detection in the actual MPR UI and reopen its saved workspace."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtTest import QTest

from test_mpr_voi_qml import _owner
from test_dicom_tags import make_dicom, qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, descendants, find
from voxplane.core.dicom_scanner import _build_series_record, _read_instance
from voxplane.core.nrrd_exchange import read_nrrd
from voxplane.infrastructure import managed_ai
from voxplane.model import DicomFolderScanSnapshot


def sphere_series(tmp_path):
    z, y, x = np.ogrid[:48, :64, :64]
    sphere = ((z-21)*1.25)**2 + ((x-29)*.703125)**2 + ((y-37)*.703125)**2 < 36
    pixels = np.where(sphere, 1074, 174).astype(np.uint16)
    pixels[:, :, 0] = 0  # DICOM padding, represented as NaN in the viewer.
    instances = []
    for k, plane in enumerate(pixels):
        path = tmp_path / f"nodule-{k}.dcm"
        ds = make_dicom(path, 1000+k)
        ds.PatientID = "NODULE-TEST"
        ds.NumberOfFrames = 1
        ds.PixelSpacing = [.703125, .703125]
        ds.SliceThickness = 1.25
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [-80, -100, -200+k*1.25]
        ds.PixelPaddingValue = 0
        ds.PixelData = plane.tobytes()
        ds.save_as(path, enforce_file_format=True)
        instances.append(_read_instance(path))
    return _build_series_record(instances)


def panel_click(window, name):
    item = find(window, name)
    item.forceActiveFocus(Qt.TabFocusReason)
    click(window, item)


def overlays(tab):
    views = [v for v in tab.viewports_by_id.values() if v.viewportType in ("axial", "coronal", "sagittal")]
    return [row for v in views for row in v.voiOverlays if row["id"] == "nodule-candidate"]


def amber_pixels(window):
    frame = window.grabWindow().convertToFormat(QImage.Format_RGBA8888)
    pixels = np.frombuffer(frame.constBits(), np.uint8).reshape(frame.height(), frame.width(), 4)
    return np.count_nonzero(np.all(pixels[..., :3] == (255, 185, 71), axis=2))


@pytest.mark.parametrize("real_model", [
    False,
    pytest.param(True, marks=pytest.mark.skipif(
        not all(os.environ.get(k) for k in ("VOXPLANE_NODULE_PYTHON", "VOXPLANE_NODULE_BUNDLE")),
        reason="External MONAI runtime and local bundle required")),
])
def test_run_review_locate_restore_and_hide(sidebar_scene, tmp_path, monkeypatch, real_model):
    window, app, _, warnings = sidebar_scene
    app.languageController.selectLanguage("en-US")
    window.resize(1280, 800)
    record = sphere_series(tmp_path)
    snapshot = DicomFolderScanSnapshot(tmp_path, 48, 48, 0, [record])
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    workspace = app.workspaceController
    workspace.createTab(record.series_instance_uid, "Lung nodule phantom", "mpr")
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    tab = workspace.activeTab
    analysis = app.ctAnalysisController
    paths = SimpleNamespace(python=Path(os.getenv("VOXPLANE_NODULE_PYTHON", "python")),
                            models=Path(os.getenv("VOXPLANE_NODULE_BUNDLE", ".")), env={})
    monkeypatch.setattr(managed_ai, "status", lambda *args, **kwargs: "ready")
    monkeypatch.setattr(managed_ai, "install", lambda *args, **kwargs: paths)
    expected = np.array([-80 + 29*.703125, -100 + 37*.703125, -200 + 21*1.25])
    if not real_model:
        def run_worker(command, log, cancel, receive, **kwargs):
            root = Path(command[-1])
            pixels, _, _ = read_nrrd(root / "source.nrrd")
            assert np.isfinite(pixels).all() and pixels.min() == -1024
            (root / "result.json").write_text(json.dumps(dict(
                model="lung_nodule_ct_detection", protocol=1, coordinate_system="LPS", units="mm",
                candidates=[dict(score=.83, center_lps_mm=expected.tolist(),
                                 box_lps_mm=np.r_[expected-6, expected+6].tolist())])))
        monkeypatch.setattr("voxplane.ui.controller.ct_analysis_controller.run_process", run_worker)

    click(window, find(window, "primaryTool-segmentation"))
    assert not app.settingsController.values["services"]["aiEnabled"]
    click(window, find(window, "ctAiOpen"))
    panel = find(window, "ctTaskPanel")
    panel_click(window, "ctAiEnable")
    assert app.settingsController.values["services"]["aiEnabled"] and not analysis.activeTool
    panel_click(window, "ctAiTask_nodules")
    panel_click(window, "ctAiAnalyze")
    wait_until(lambda: not analysis.activeTool, timeout=180000)
    rows = analysis.resultFor(tab, "nodules").get("candidates", [])
    assert rows, analysis.statusMessage
    assert find(window, "ctAnalysisStatus").property("text") == "Analysis complete"
    assert np.linalg.norm(np.array(rows[0]["center_lps_mm"]) - expected) < 2
    assert find(window, "ctAnalysisRows").property("count") == len(rows)
    combo = find(window, "ctAiReview")
    combo.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    wait_until(lambda: analysis.resultFor(tab, "nodules")["candidates"][0].get("review") == "accepted")
    panel_click(window, "ctAiLocate")
    wait_until(lambda: panel.isVisible() and len(overlays(tab)) == 3)
    center = np.asarray(rows[0]["center_lps_mm"])
    views = [v for v in tab.viewports_by_id.values() if v.viewportType in ("axial", "coronal", "sagittal")]
    # A large detection can intersect the old slices too. Wait for the actual
    # rendered planes to pass through the selected physical center.
    def planes_centered():
        for view in views:
            geometry = view._plane_geometry
            distance = np.dot(center - geometry.image_origin_patient, geometry.navigation_direction_patient)
            if abs(distance) > .001:
                return False
        return True
    wait_until(planes_centered, timeout=10000)
    assert all(len(row["polygon"]) == 4 for row in overlays(tab))
    np.testing.assert_allclose(tab._target_mpr_state.frame.center_patient, rows[0]["center_lps_mm"])
    wait_until(lambda: amber_pixels(window) > 30)
    assert window.grabWindow().save(str(tmp_path / "located.png"))

    panel_click(window, "ctAiEditCandidate")
    voi = tab.voiController
    assert voi.editMode == "paint" and len(voi.records) == 1
    lesion = voi.records[0]
    assert not lesion["mask"].any() and lesion["name"] == "Candidate lesion 1"
    # Place a brush stroke in the visible axial canvas.
    wait_until(lambda: not any(v.render_pending for v in views))
    axial = next(v for v in views if v.viewportType == "axial")
    pixel = next(item for item in descendants(window.contentItem())
                 if item.objectName() == "dicomPixelLayer" and _owner(item) is axial)
    g = axial._plane_geometry
    delta = center - g.image_origin_patient
    col = np.dot(delta, g.column_direction_patient) / g.column_spacing + .5
    row = np.dot(delta, g.row_direction_patient) / g.row_spacing + .5
    point = pixel.mapToScene(QPointF(col - 4, row + 2)).toPoint()
    end = pixel.mapToScene(QPointF(col + 4, row + 2)).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.mouseMove(window, end, 20)
    assert voi._draft is not None
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
    wait_until(lambda: voi.records[0]["mask"].any())
    mask = voi.records[0]["mask"]
    count = mask.sum()
    expected_counts = [int(mask.any(axis=axes).sum()) for axes in ((1, 2), (0, 2), (0, 1))]
    assert analysis.lesionMaskExtent(tab) == expected_counts
    assert find(window, "ctAiLesionSpan").property("text").endswith(" × ".join(map(str, expected_counts)))
    mode = find(window, "segmentationEditMode")
    mode.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    assert voi.editMode == "erase"
    voi.setBrushDiameter(2)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    assert 0 < voi.records[0]["mask"].sum() < count
    expected_mask = voi.records[0]["mask"].copy()
    assert window.grabWindow().save(str(tmp_path / "edited-lesion.png"))

    doc = app.workspaceDocumentController
    filename = tmp_path / "nodules.voxworkspace"
    assert doc.save_to(filename)
    wait_until(lambda: not doc.busy)
    assert filename.is_file(), doc.message
    assert doc.restore_from(filename)
    wait_until(lambda: not doc.busy and workspace.activeLoadState.status == "ready", timeout=20000)
    tab = workspace.activeTab
    wait_until(lambda: len(overlays(tab)) == 3)
    assert analysis.resultFor(tab, "nodules")["candidates"][0]["review"] == "accepted"
    assert analysis.resultFor(tab, "nodules")["lesionIndex"] == 0 and analysis.canReturnToLesion(tab)
    np.testing.assert_allclose(tab._target_mpr_state.frame.center_patient, rows[0]["center_lps_mm"])
    for view in tab.viewports_by_id.values():
        if view.viewportType in ("axial", "coronal", "sagittal"):
            position = view.crosshairImagePosition
            patient = view._plane_geometry.image_point_to_patient(column=position.x(), row=position.y())
            np.testing.assert_allclose(patient, center, atol=1e-5)
    app.settingsController.setValue("services", "aiEnabled", False)
    click(window, find(window, "ctAiOpen"))
    assert find(window, "ctAiEnable").isVisible()
    panel_click(window, "ctAiHideBox")
    wait_until(lambda: not overlays(tab))
    wait_until(lambda: amber_pixels(window) < 30)
    panel_click(window, "ctAiEditCandidate")
    assert len(tab.voiController.records) == 1 and tab.voiController.selectedId == lesion["id"]
    np.testing.assert_array_equal(tab.voiController.records[0]["mask"], expected_mask)
    assert not warnings, warnings


def test_ct_panel_opt_in_queue_cancel_retry_and_zero(sidebar_scene, monkeypatch, tmp_path):
    from threading import Event
    import voxplane.ui.controller.ct_analysis_controller as ct_analysis

    window, app, records, warnings = sidebar_scene
    window.resize(1280, 800)
    app.languageController.selectLanguage("en-US")
    workspace = app.workspaceController
    workspace.createTab(records[0].series_instance_uid, "CT AI task queue", "mpr")
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    tab = workspace.activeTab
    analysis = app.ctAnalysisController
    entered, release = Event(), Event()
    calls = []
    reporters = []
    installed = set()
    fail_renal = True
    failure_detail = (
        "temporary model failure while initializing the runtime. "
        "The model could not be opened in the selected environment. "
        "Check the installation and retry the unfinished task."
    )

    def install(tool, cancel, progress, **kwargs):
        calls.append(tool)
        reporters.append(progress)
        entered.set()
        assert release.wait(10)
        if not cancel.is_set():
            installed.add(tool)
        return SimpleNamespace()

    def analyze(task, paths, volume, phase, mask, cancel):
        nonlocal fail_renal
        if task == "renalCysts":
            if fail_renal:
                fail_renal = False
                raise RuntimeError(failure_detail)
            return dict(model="total", version="test", lesions=[]), [], {}
        return dict(model="lung_nodule_ct_detection", candidates=[], checkpoint_sha256="fixture")

    monkeypatch.setattr(managed_ai, "status", lambda tool, **kwargs: "ready" if tool in installed else "available")
    monkeypatch.setattr(managed_ai, "install", install)
    monkeypatch.setattr(ct_analysis, "_analyze", analyze)
    click(window, find(window, "primaryTool-segmentation"))
    assert not any(i.isVisible() and i.objectName() == "automaticSegmentationButton"
                   for i in descendants(window.contentItem()))
    click(window, find(window, "ctAiOpen"))
    assert not any(i.isVisible() and i.objectName() == "ctAiResultsTask" for i in descendants(window.contentItem()))
    assert "Settings → AI" in find(window, "ctAiOptInHelp").property("text")
    assert window.grabWindow().save(str(tmp_path / "task-opt-in.png"))
    panel_click(window, "ctAiEnable")
    assert not calls and not analysis.activeTool
    run = find(window, "ctAiAnalyze")
    panel = find(window, "rightPanel")
    reading = find(window, "workspaceLoader")
    # A stationary panel can still move the results picker under the pointer.
    controls = (
        panel, reading, run, find(window, "ctAiTask_nodules"),
        find(window, "ctAiTask_renalCysts"), find(window, "ctAiResultsTask"),
    )

    def action_layout():
        QTest.qWait(40)
        return {item.objectName(): (item.mapToScene(QPointF()), item.width(), item.height()) for item in controls}

    initial = action_layout()
    panel_click(window, "ctAiTask_nodules")
    assert action_layout() == initial
    panel_click(window, "ctAiTask_renalCysts")
    assert action_layout() == initial
    assert run.property("text") == "Install and analyze"
    summary = find(window, "ctAiDownloadSummary")
    needs = summary.property("text")
    assert "TotalSegmentator CT" in needs and "10 GiB" in needs
    assert "MONAI Lung Nodule CT Detection" in needs and "4 GiB" in needs
    try:
        panel_click(window, "ctAiAnalyze")
        wait_until(entered.is_set)
        assert find(window, "ctAiState_renalCysts").property("text").startswith("Queued")
        assert find(window, "ctAiState_nodules").property("text").startswith("Installing")
        assert run.property("text") == "Cancel task" and run.isEnabled()
        assert action_layout() == initial
        progress = find(window, "ctAiProgress")
        status = find(window, "ctAnalysisStatus")
        scroll = find(window, "ctAiTaskScroll")
        assert progress.isVisible() and status.isVisible() and status.property("text")
        assert scroll.mapToScene(QPointF(0, scroll.height())).y() <= status.mapToScene(QPointF()).y()
        assert progress.mapToScene(QPointF(0, progress.height())).y() <= run.mapToScene(QPointF()).y()
        assert window.grabWindow().save(str(tmp_path / "task-queue.png"))
        # If the viewport grows by a line, Flickable clamps contentY at the
        # bottom and shifts the previous run's review controls under the mouse.
        report, = reporters
        report("Downloading models/model.pt")
        report(managed_ai.DownloadProgress(116 << 20, 233 << 20))
        wait_until(lambda: analysis.downloadPercent == 49 and status.property("lineCount") == 2)
        assert action_layout() == initial
        viewport_height = scroll.height()
        report("Checking installed runtime")
        wait_until(lambda: analysis.downloadPercent < 0 and status.property("lineCount") == 1)
        assert action_layout() == initial
        assert scroll.height() == viewport_height
        panel_click(window, "ctAiAnalyze")
    finally:
        release.set()
    wait_until(lambda: not analysis.activeTool)
    assert calls == ["nodules"]
    assert find(window, "ctAiState_renalCysts").property("text").startswith("Cancelled")
    assert run.property("text") == "Retry unfinished tasks"
    assert action_layout() == initial
    panel_click(window, "ctAiAnalyze")
    wait_until(lambda: not analysis.activeTool)
    assert calls == ["nodules", "nodules", "totalseg"]
    assert failure_detail in find(window, "ctAiState_renalCysts").property("text")
    assert run.property("text") == "Retry unfinished tasks"
    assert action_layout() == initial
    detail = find(window, "ctAiFailureDetails")
    assert detail.isVisible() and failure_detail in detail.property("text")
    assert not detail.property("truncated")
    assert not status.isVisible()
    assert window.grabWindow().save(str(tmp_path / "task-retry.png"))
    panel_click(window, "ctAiAnalyze")
    wait_until(lambda: not analysis.activeTool)
    assert calls == ["nodules", "nodules", "totalseg", "totalseg"]
    assert len(analysis.runsFor(tab, "nodules")) == 1
    assert run.property("text") == "Run selected tasks again"
    assert not progress.isVisible()
    assert not detail.isVisible()
    assert status.isVisible() and status.property("text") == "Analysis complete"
    assert action_layout() == initial
    assert installed == {"nodules", "totalseg"} and not summary.isVisible()
    assert analysis.resultFor(tab, "renalCysts")["lesions"] == []
    assert "Findings: 0" in find(window, "ctAiResultSummary").property("text")
    assert find(window, "ctAiRuns").property("count") == 1
    assert window.grabWindow().save(str(tmp_path / "task-results.png"))
    assert not warnings, warnings


def test_saved_renal_mask_visibility_and_deleted_mask_actions(sidebar_scene):
    from test_ct_radiomics_qml import add_mask
    from voxplane.core.ct_analysis_state import group_key

    window, app, records, warnings = sidebar_scene
    app.languageController.selectLanguage("en-US")
    workspace = app.workspaceController
    workspace.createTab(records[0].series_instance_uid, "Saved renal findings", "mpr")
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    tab = workspace.activeTab
    record = add_mask(tab, (0, 42, 39), "Renal finding")
    voi = tab.voiController
    volume = tab.activeViewport._voi_volume
    center = (volume.geometry.voxel_to_patient @ [1, 45, 42, 1])[:3]
    report = dict(model="total-fast-297", version="2.18.0", completed="2026-11-24", runId="saved-run",
                  lesions=[dict(id=record["id"], center_lps_mm=center.tolist(), volume_ml=0.2,
                                number=1, side="left", review="pending")])
    tab._ct_analysis = {group_key(volume, voi._phase): {"runs": {"renalCysts": [report]}}}
    voi.setEnabled(False)
    click(window, find(window, "ctAiOpen"))
    assert not app.settingsController.values["services"]["aiEnabled"]
    assert find(window, "ctAiResultsTask").property("count") == 1
    assert find(window, "ctAiLesionGeometry").property("text").startswith("Original model estimate")
    visible = find(window, "ctAiShowMask")
    assert not visible.property("checked")
    panel_click(window, "ctAiShowMask")
    assert voi.enabled and voi.items[0]["visible"] and visible.property("checked")
    assert find(window, "ctAiEditCandidate").isEnabled() and find(window, "ctAiLesionRadiomics").isEnabled()
    tab.activeViewport.apply_pan(850, -420)
    panel_click(window, "ctAiLocate")
    _assert_centered(window, tab, center)
    voi.remove(record["id"])
    assert not find(window, "ctAiEditCandidate").isEnabled() and not find(window, "ctAiLesionRadiomics").isEnabled()
    assert "removed" in find(window, "ctAiLesionNotice").property("text")
    assert find(window, "ctAiLocate").isEnabled() and find(window, "ctAiReview").isEnabled()
    assert not warnings, warnings


def _assert_centered(window, tab, center):
    """Check the physical point on all displayed images, not just the MPR state."""
    views = [v for v in tab.viewports_by_id.values() if v.viewportType in ("axial", "sagittal", "coronal")]
    assert len(views) == 3

    def ready():
        for view in views:
            g = view._plane_geometry
            if view.render_pending or not g or abs((center - g.image_origin_patient) @ g.navigation_direction_patient) > 1e-5:
                return False
        return True

    wait_until(ready, timeout=10000)
    layers = [item for item in descendants(window.contentItem()) if item.objectName() == "dicomPixelLayer"]
    for view in views:
        pixel = next(item for item in layers if _owner(item) is view)
        g = view._plane_geometry
        offset = center - g.image_origin_patient
        col = np.dot(offset, g.column_direction_patient) / g.column_spacing + .5
        row = np.dot(offset, g.row_direction_patient) / g.row_spacing + .5
        assert 0 <= col <= pixel.width() and 0 <= row <= pixel.height()
        canvas = next(item for item in descendants(window.contentItem())
                      if item.objectName() == "mprVoiOverlay" and _owner(item) is view)
        point = pixel.mapToItem(canvas, QPointF(col, row))
        np.testing.assert_allclose((point.x(), point.y()), (canvas.width()/2, canvas.height()/2),
                                   rtol=0, atol=.5, err_msg=view.viewportType)


@pytest.mark.parametrize("oblique", [False, True])
def test_locate_ct_candidate_after_zoom_pan_and_rotation(sidebar_scene, oblique):
    window, app, records, warnings = sidebar_scene
    window.resize(1280, 800)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT findings", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    tab = ws.activeTab
    _add_nodule_history(tab)
    ctrl = app.ctAnalysisController
    panel_click(window, "ctAiOpen")
    ctrl.selectRun(tab, "nodules", "old")
    rows = ctrl.resultFor(tab, "nodules")["candidates"]
    views = [v for v in tab.viewports_by_id.values() if v.viewportType in ("axial", "sagittal", "coronal")]

    def transforms():
        return [(v.zoom, v.rotationDegrees, v.horizontalFlip, v.verticalFlip) for v in views]

    for i, view in enumerate(views):
        view.setZoom(3.5+i)
        view.apply_rotation(33+i*90)
        view.applyTransformAction("rotate:mirror-h" if i else "rotate:mirror-v")
        view.apply_pan(-600, 850)
    if oblique:
        tab._handle_mpr_3d_rotation_requested((0., 1., 0.), np.deg2rad(65))
        wait_until(lambda: all(not v.render_pending for v in views))
    initial = transforms()
    for action, index in (("ctAiLocate", 0), ("ctAiNext", 1), ("ctAiLocate", 1)):
        # Repeating Locate after panning must also work without a reslice.
        panel_click(window, action)
        _assert_centered(window, tab, np.array(rows[index]["center_lps_mm"]))
        assert transforms() == initial
        wait_until(lambda: amber_pixels(window) > 30)
        for view in views:
            view.apply_pan(570, -620)
    window.resize(1160, 770)
    QTest.qWait(50)
    # Ordinary crosshair movement still leaves the image under the pointer.
    tab._handle_crosshair_center_change_requested(tuple(rows[0]["center_lps_mm"]))
    wait_until(lambda: all(not v.render_pending for v in views))
    assert all((v.panX, v.panY) == (570, -620) for v in views)
    assert not warnings, warnings


def test_workspace_mask_result_pan_after_selection(sidebar_scene):
    from test_ct_radiomics_qml import add_mask

    window, app, records, warnings = sidebar_scene
    window.resize(1280, 800)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "Saved mask", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    tab = ws.activeTab
    record = add_mask(tab, (0, 28, 21), "Saved mask")
    tab.activeViewport.apply_pan(690, 535)
    inventory = app.workspaceResults
    inventory.refresh("workspace")
    entry, = inventory.rows
    assert inventory.locate(entry["key"])
    assert tab.voiController.selectedId == record["id"]
    _assert_centered(window, tab, np.array(record["region"].center))
    assert not warnings, warnings


def test_locate_same_candidate_after_independent_measurement(sidebar_scene):
    from test_workspace_persistence import draw_length

    window, app, records, warnings = sidebar_scene
    window.resize(1280, 800)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT planes", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    tab = ws.activeTab
    _add_nodule_history(tab)
    ctrl = app.ctAnalysisController
    axial = next(v for v in tab.viewports_by_id.values() if v.viewportType == "axial")
    volume = axial._voi_volume
    other = (volume.geometry.voxel_to_patient @ [0, 45, 40, 1])[:3]
    tab._handle_crosshair_center_change_requested(tuple(other))
    wait_until(lambda: not tab._active_mpr_requests)
    mid = draw_length(axial)
    panel_click(window, "ctAiOpen")
    ctrl.selectRun(tab, "nodules", "old")
    center = np.array(ctrl.resultFor(tab, "nodules")["candidates"][0]["center_lps_mm"])
    panel_click(window, "ctAiLocate")
    _assert_centered(window, tab, center)
    # Recalling a measurement changes only its plane. The tab's shared
    # target still equals the candidate, but the axial pixels no longer do.
    tab.measurementResults.locate(axial.viewportId + ":" + mid)
    wait_until(lambda: not tab._active_mpr_requests and axial.measurementController.selectedMeasurementId == mid)
    assert axial._independent_measurement_source
    np.testing.assert_allclose(tab._target_mpr_state.frame.center_patient, center)
    panel_click(window, "ctAiLocate")
    wait_until(lambda: not tab._active_mpr_requests)
    assert not axial._independent_measurement_source
    _assert_centered(window, tab, center)
    assert not axial.measurementController.measurementItems
    assert not warnings, warnings


def _add_nodule_history(tab):
    from voxplane.core.ct_analysis_state import group_key
    from voxplane.core.nodule_detection import validate_candidates

    volume = tab.activeViewport._voi_volume
    affine = volume.geometry.voxel_to_patient
    shape = list(volume.modality_pixels.shape)
    positions = [(affine @ [1, 45, col, 1])[:3] for col in (40, 58)]
    reports = []
    for run_id in ("old", "new"):
        report = dict(model="lung_nodule_ct_detection", protocol=1, coordinate_system="LPS", units="mm",
                      affine=affine.tolist(), shape=shape, candidates=[
                          dict(score=score, center_lps_mm=center.tolist(),
                               box_lps_mm=np.r_[center - .4, center + .4].tolist())
                          for center, score in zip(positions, (.9, .8))],
                      series=volume.series_uid, fingerprint=volume.fingerprint, phase=None,
                      checkpoint_sha256="model", batchId="batch", version="test", runId=run_id, completed="today")
        report["candidates"] = validate_candidates(report, affine, shape)
        reports.append(report)
    tab._ct_analysis = {group_key(volume, None): dict(runs={"nodules": reports})}


@pytest.mark.parametrize("name", ["ctAiReview", "ctAiRuns", "ctAnalysisRows", "ctAiEditCandidate"])
def test_changing_ct_results_cancels_an_unfinished_review(sidebar_scene, name):
    from test_tag_qml import settled_point

    window, app, records, warnings = sidebar_scene
    window.resize(1280, 800)
    app.settingsController.setValue("services", "aiEnabled", True)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "Follow-up review", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    tab = ws.activeTab
    _add_nodule_history(tab)
    ctrl = app.ctAnalysisController
    panel_click(window, "ctAiOpen")
    ctrl.selectRun(tab, "nodules", "old")
    item = find(window, name)
    item.forceActiveFocus(Qt.TabFocusReason)
    editing = name == "ctAiEditCandidate"
    if editing:
        point = settled_point(item)
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
        assert item.property("pressed")
    else:
        click(window, item)
        wait_until(lambda: item.property("highlightedIndex") >= 0)

    # The newly selected run has the same candidate index and geometry.
    ctrl.selectRun(tab, "nodules", "new")
    if editing:
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
        assert not tab.voiController._record()
    else:
        wait_until(lambda: item.property("highlightedIndex") == -1)
    assert ctrl.resultFor(tab, "nodules")["runId"] == "new"
    review = find(window, "ctAiReview")
    assert review.property("currentIndex") == 0
    review.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    assert ctrl.resultFor(tab, "nodules")["candidates"][0]["review"] == "accepted"
    ctrl.selectRun(tab, "nodules", "old")
    assert review.property("currentIndex") == 0
    assert not warnings, warnings


@pytest.mark.parametrize("compact", [False, True])
def test_return_to_saved_run_and_candidate_after_edit_and_radiomics(sidebar_scene, tmp_path, compact, monkeypatch):
    from PySide6.QtCore import QObject, QRect, QSize
    from voxplane.core.ct_analysis_state import group_key

    window, app, records, warnings = sidebar_scene
    app.languageController.selectLanguage("en-US")
    if compact:
        geometry = app.windowManager._window_geometry["main"]
        desktop = QRect(geometry.client_area())
        desktop.setSize(QSize(800, 600))
        monkeypatch.setattr(geometry, "client_area", lambda: desktop)
        geometry.fit()
    else:
        window.resize(1280, 800)
    workspace = app.workspaceController
    workspace.createTab(records[0].series_instance_uid, "Follow-up review", "mpr")
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    tab = workspace.activeTab
    volume = tab.activeViewport._voi_volume
    _add_nodule_history(tab)
    ctrl = app.ctAnalysisController
    panel_click(window, "ctAiOpen")
    wait_until(lambda: find(window, "ctAnalysisRows").property("count") == 2)
    ctrl.selectRun(tab, "nodules", "old")
    panel_click(window, "ctAiNext")
    wait_until(lambda: ctrl.resultFor(tab, "nodules").get("lesionIndex") == 1)
    ctrl.selectRun(tab, "nodules", "new")
    assert find(window, "ctAnalysisRows").property("currentIndex") == 0
    ctrl.selectRun(tab, "nodules", "old")
    assert find(window, "ctAnalysisRows").property("currentIndex") == 1
    center = np.array(ctrl.resultFor(tab, "nodules")["candidates"][1]["center_lps_mm"])
    for view in tab.viewports_by_id.values():
        view.setZoom(4.)
    panel_click(window, "ctAiEditCandidate")
    voi = tab.voiController
    record = voi._record()
    assert not record["mask"].any() and not voi.brushSphere
    target_window = window
    if compact:
        popup = window.findChild(QObject, "compactVolumePanel")
        wait_until(lambda: popup.property("opened"))
        wait_until(lambda: popup.findChild(QObject, "mprVoiPanel") is not None)
        target_window = popup.findChild(QObject, "mprVoiPanel").window()
    _assert_centered(window, tab, center)
    assert find(target_window, "ctAiLesionSpan").property("text").endswith("0 × 0 × 0")
    panel_click(target_window, "ctAiUseSphere")
    assert voi.brushSphere and not record["mask"].any()
    panel_click(target_window, "ctAiReturnToLesion")
    if compact:
        wait_until(lambda: not popup.property("visible"))
        # Offscreen Qt can retain keyboard focus on a closed native popup.
        # Restore its owner so Tab focus can actually scroll the next action into view.
        if QGuiApplication.platformName() == "offscreen":
            window.requestActivate()
            wait_until(lambda: QGuiApplication.focusWindow() == window)
    _assert_centered(window, tab, center)
    assert find(window, "ctAnalysisRows").property("currentIndex") == 1
    assert ctrl.resultFor(tab, "nodules")["runId"] == "old"
    action = find(window, "ctAiLesionRadiomics")
    scroll = find(window, "ctAiTaskScroll")
    action.forceActiveFocus(Qt.TabFocusReason)
    wait_until(lambda: action.hasActiveFocus() and 0 <= action.mapToItem(scroll, 0, 0).y()
               <= scroll.height() - action.height() + 1)
    click(window, action)
    assert not find(window, "ctAiConfirmMask").isEnabled()
    panel_click(window, "ctAiReturnToLesion")
    assert find(window, "ctAnalysisRows").property("currentIndex") == 1
    doc = app.workspaceDocumentController
    path = tmp_path / "selected-finding.voxworkspace"
    tab.historyController.capture()
    assert doc.save_to(path)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    ctrl.selectRun(tab, "nodules", "new")
    assert doc.restore_from(path)
    wait_until(lambda: not doc.busy and not doc.restoring, timeout=15000)
    restored = workspace.activeTab
    wait_until(lambda: ctrl.resultFor(restored, "nodules").get("lesionIndex") == 1)
    assert ctrl.resultFor(restored, "nodules")["runId"] == "old"
    assert ctrl.canReturnToLesion(restored) and restored.voiController.brushSphere
    restored.voiController.remove(record["id"])
    assert not ctrl.canReturnToLesion(restored)
    if not compact:
        # Older workspaces only recorded the candidate whose box was visible.
        group = restored._ct_analysis[group_key(volume, None)]
        group.pop("reviewTarget")
        group["runs"]["nodules"][0].pop("lesionIndex")
        legacy_path = tmp_path / "legacy-position.voxworkspace"
        assert doc.save_to(legacy_path)
        wait_until(lambda: not doc.busy)
        assert not doc.isError, doc.message
        assert doc.restore_from(legacy_path)
        wait_until(lambda: not doc.busy and not doc.restoring, timeout=15000)
        legacy = workspace.activeTab
        wait_until(lambda: ctrl.resultFor(legacy, "nodules").get("runId") == "old")
        assert ctrl.resultFor(legacy, "nodules").get("lesionIndex") == 1
        ctrl.selectRun(legacy, "nodules", "new")
        ctrl.selectRun(legacy, "nodules", "old")
        assert ctrl.resultFor(legacy, "nodules")["lesionIndex"] == 1
    assert not warnings, warnings
