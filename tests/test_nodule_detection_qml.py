"""Review a detection in the actual MPR UI and reopen its saved workspace."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtGui import QImage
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


def button(dialog, caption):
    def target():
        return next((item for item in descendants(dialog.property("contentItem"))
                     if item.isVisible() and item.property("text") == caption
                     and item.metaObject().indexOfSignal("clicked()") >= 0), None)
    wait_until(lambda: target() is not None)
    return target()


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
    click(window, find(window, "ctAiOpen_nodules"))
    dialog = window.findChild(QObject, "ctAnalysisDialog")
    assert dialog.property("visible")
    click(window, find(window, "ctAiAnalyze"))
    wait_until(lambda: not analysis.activeTool, timeout=90000)
    rows = analysis.resultFor(tab, "nodules").get("candidates", [])
    assert rows, analysis.statusMessage
    assert find(window, "ctAnalysisStatus").property("text") == "Analysis complete"
    assert np.linalg.norm(np.array(rows[0]["center_lps_mm"]) - expected) < 2
    assert find(window, "ctAnalysisRows").property("count") == len(rows)
    combo = next(i for i in descendants(dialog.property("contentItem")) if i.property("choices") is not None)
    combo.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    wait_until(lambda: analysis.resultFor(tab, "nodules")["candidates"][0].get("review") == "accepted")
    click(window, button(dialog, "Locate"))
    wait_until(lambda: not dialog.property("visible") and len(overlays(tab)) == 3)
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

    click(window, find(window, "ctAiOpen_nodules"))
    click(window, find(window, "ctAiEditCandidate_0"))
    voi = tab.voiController
    assert voi.editMode == "paint" and len(voi.records) == 1
    lesion = voi.records[0]
    assert not lesion["mask"].any() and lesion["name"] == "Candidate lesion 1"
    # Place a brush stroke in the visible axial canvas.
    wait_until(lambda: not dialog.property("visible") and not any(v.render_pending for v in views))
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
    count = voi.records[0]["mask"].sum()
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
    np.testing.assert_allclose(tab._target_mpr_state.frame.center_patient, rows[0]["center_lps_mm"])
    click(window, find(window, "ctAiOpen_nodules"))
    dialog = window.findChild(QObject, "ctAnalysisDialog")
    click(window, button(dialog, "Hide candidate box"))
    QTest.keyClick(window, Qt.Key_Escape)
    wait_until(lambda: not dialog.property("visible") and not overlays(tab))
    wait_until(lambda: amber_pixels(window) < 30)
    click(window, find(window, "ctAiOpen_nodules"))
    click(window, find(window, "ctAiEditCandidate_0"))
    assert len(tab.voiController.records) == 1 and tab.voiController.selectedId == lesion["id"]
    np.testing.assert_array_equal(tab.voiController.records[0]["mask"], expected_mask)
    assert not warnings, warnings
