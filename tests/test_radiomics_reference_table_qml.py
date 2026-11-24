"""Compare rendered cells and exported CSV with two upstream lung CT baselines."""
import csv
import os
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QLocale, QObject, QPointF, Qt
from PySide6.QtTest import QTest

from test_dicom_tags import make_dicom, qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import click, descendants, find
from voxplane.core.nrrd_exchange import read_nrrd
from voxplane.infrastructure import managed_ai
from voxplane.infrastructure.radiomics_bridge import FEATURES


def write_reference_series(folder, image, affine, case):
    """Wrap upstream HU samples in a CT series for the viewer's DICOM importer."""
    folder.mkdir()
    spacing = np.linalg.norm(affine[:3, :3], axis=0)
    orientation = (affine[:3, :3] / spacing)[:, [2, 1]].T.flatten().tolist()
    for k, plane in enumerate(image):
        path = folder / f"{k+1:03d}.dcm"
        ds = make_dicom(path, k + 1)
        del ds.NumberOfFrames
        ds.PatientName, ds.PatientID = "PyRadiomics", case
        ds.StudyDescription = "PyRadiomics reference CT"
        ds.SeriesDescription = f"PyRadiomics · {case}"
        ds.SeriesInstanceUID += "." + case[-1]
        ds.Rows, ds.Columns = plane.shape
        ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 15, 1
        ds.ImagePositionPatient = (affine[:3, 3] + k * affine[:3, 0]).tolist()
        ds.ImageOrientationPatient = orientation
        ds.PixelSpacing = spacing[1:].tolist()
        ds.SliceThickness = spacing[0]
        ds.RescaleType, ds.RescaleSlope, ds.RescaleIntercept = "HU", 1, 0
        ds.WindowCenter, ds.WindowWidth = -500, 1500
        ds.PixelData = plane.astype("<i2", copy=False).tobytes()
        ds.save_as(path, enforce_file_format=True)


@pytest.mark.parametrize("case", ["lung1", "lung2"])
def test_reference_values_through_local_mpr_ui(scene, tmp_path, monkeypatch, case):
    data = os.environ.get("VOXPLANE_PYRADIOMICS_REFERENCE_DATA")
    runtime = os.environ.get("VOXPLANE_RADIOMICS_MANAGED_ROOT")
    if not data or not runtime:
        pytest.skip("Set the upstream reference data directory and managed runtime root")
    data = Path(data)
    assert managed_ai.status("radiomics", root=runtime) == "ready"
    image, affine, _ = read_nrrd(data / f"{case}_image.nrrd")
    label_path = data / f"{case}_label.nrrd"
    label, mask_affine, _ = read_nrrd(label_path)
    np.testing.assert_allclose(mask_affine, affine)
    folder = tmp_path / case
    write_reference_series(folder, image, affine, case)

    window, app, warnings = scene
    window.resize(1440, 900)
    app.languageController.selectLanguage("zh-CN")
    app.ctAnalysisController.root = Path(runtime)
    # Drive the actual controls. Replace native OS file choosers with test paths.
    monkeypatch.setattr("voxplane.ui.controller.panel_controller.select_import_paths", lambda *args: [str(folder)])
    click(window, find(window, "sidebarOpenFolder"))
    panel = app.panelController
    wait_until(lambda: not panel.scanning and bool(panel.activeSeriesUid), timeout=30000)
    if panel.importTaskOpen:
        click(window, find(window, "importTaskClose"))
    click(window, find(window, "openView-mpr"))
    ws = app.workspaceController
    wait_until(lambda: ws.activeTabType == "mpr" and ws.activeLoadState.status == "ready", timeout=30000)
    tab = ws.activeTab
    volume = tab.activeViewport._voi_volume
    np.testing.assert_array_equal(volume.modality_pixels, image)
    np.testing.assert_allclose(volume.geometry.voxel_to_patient, affine, atol=1e-6)

    monkeypatch.setattr("voxplane.ui.controller.dicom_results_controller.QFileDialog.getOpenFileName",
                        lambda *args: (str(label_path), ""))
    click(window, find(window, "primaryTool-import"))
    click(window, find(window, "importSegmentation"))
    wait_until(lambda: not app.exportController.dicomResults.busy)
    assert not app.exportController.dicomResults.isError, app.exportController.dicomResults.message
    click(window, find(window, "manageImportedSegments"))
    selected = tab.voiController.records[0]
    offset, crop = selected["mask_offset"], selected["mask"]
    slices = tuple(slice(start, start + n) for start, n in zip(offset, crop.shape))
    np.testing.assert_array_equal(crop, label[slices] == 1)
    assert np.count_nonzero(crop) == np.count_nonzero(label == 1)
    assert window.grabWindow().save(str(tmp_path / f"{case}-mpr.png"))
    click(window, find(window, "ctAiOpen_radiomics"))
    click(window, find(window, "ctAiConfirmMask"))
    click(window, find(window, "ctAiAnalyze"))
    wait_until(lambda: not app.ctAnalysisController.activeTool, timeout=120000)
    rows = find(window, "ctAnalysisRows")
    assert rows.property("count") == 14, app.ctAnalysisController.statusMessage
    dialog = window.findChild(QObject, "ctAnalysisDialog")
    captions = {item.property("text") for item in descendants(dialog.property("contentItem")) if item.isVisible()
                and isinstance(item.property("text"), str)}
    assert {"特征", "PyRadiomics 标识", "数值", "单位", "形状", "一阶灰度统计", "纹理 · 灰度共生矩阵"} <= captions
    assert window.grabWindow().save(str(tmp_path / f"{case}-table.png"))

    path = tmp_path / f"{case}.csv"
    monkeypatch.setattr("voxplane.ui.controller.ct_analysis_controller.QFileDialog.getSaveFileName",
                        lambda *args: (str(path), ""))
    click(window, find(window, "ctAiExportCsv"))
    with path.open(encoding="utf-8-sig", newline="") as stream:
        exported = {r["name"]: r for r in csv.DictReader(stream)}
    evidence = []
    for group, features in FEATURES.items():
        with (data / "baseline" / f"baseline_{group}.csv").open() as stream:
            expected = {r["featureName"]: float(r[case]) for r in csv.DictReader(stream)
                        if r["featureName"].startswith("original_")}
        for feature, unit in features.items():
            name = f"original_{group}_{feature}"
            value_cell = find(window, "radiomicsValue_" + name)
            y = value_cell.mapToItem(rows, QPointF(0, 0)).y()
            assert 0 <= y and y + value_cell.height() <= rows.height() + 1, name
            shown = value_cell.property("text")
            value, ok = QLocale().toDouble(shown)
            displayed_unit = find(window, "radiomicsUnit_" + name).property("text")
            assert displayed_unit == ("—" if unit == "1" else unit)
            assert ok and value == pytest.approx(expected[name], rel=1e-6), (case, name, shown)
            assert float(exported[name]["value"]) == pytest.approx(expected[name], rel=1e-6)
            assert exported[name]["unit"] == unit
            evidence.append([name, shown, displayed_unit, exported[name]["value"], expected[name]])
    assert len(evidence) == len(exported) == 14
    with (tmp_path / f"{case}-comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["feature", "UI", "UI unit", "exported value", "upstream reference"])
        out.writerows(evidence)
    # The result and unit stay in view when the technical identifier column collapses.
    dialog.setProperty("width", 530)
    dialog.setProperty("height", 580)
    wait_until(lambda: not find(window, "radiomicsTable").property("showKey") and rows.property("contentHeight") > rows.height())
    header = find(window, "radiomicsValueHeading")
    heading_y = header.mapToScene(QPointF()).y()
    # Scroll to the end and verify the final value and sticky header are both visible.
    rows.positionViewAtEnd()
    last_cell = find(window, "radiomicsValue_original_glcm_JointEnergy")
    wait_until(lambda: 0 <= last_cell.mapToItem(rows, QPointF()).y()
               <= rows.height() - last_cell.height() + 1)
    assert header.mapToScene(QPointF()).y() == heading_y
    assert not warnings, warnings
    QTest.keyClick(window, Qt.Key_Escape)
