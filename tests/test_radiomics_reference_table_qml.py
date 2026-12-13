"""Compare rendered cells and exported CSV with two upstream lung CT baselines."""
import csv
import os
from pathlib import Path

import numpy as np
import pytest
import pydicom
from PySide6.QtCore import QLocale, QObject, QPointF

from qt_pointer import move_pointer

from test_dicom_tags import qt_app, wait_until
from test_bulk_import import dismiss_import_result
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
    study_uid, series_uid, frame_uid = (pydicom.uid.generate_uid() for _ in range(3))
    for k, plane in enumerate(image):
        path = folder / f"{k+1:03d}.dcm"
        meta = pydicom.dataset.FileMetaDataset()
        meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian
        meta.MediaStorageSOPClassUID = pydicom.uid.CTImageStorage
        meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
        ds = pydicom.dataset.FileDataset(path, {}, file_meta=meta, preamble=b"\0" * 128)
        ds.SOPClassUID, ds.SOPInstanceUID = meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study_uid, series_uid, frame_uid
        ds.PatientBirthDate = ds.PatientSex = ds.AccessionNumber = ""
        ds.StudyDate = ds.StudyTime = ds.StudyID = ds.ReferringPhysicianName = ""
        ds.PositionReferenceIndicator = ds.Manufacturer = ds.KVP = ds.AcquisitionNumber = ""
        ds.InstanceNumber, ds.SeriesNumber = k + 1, 1
        ds.Modality, ds.ImageType = "CT", ["DERIVED", "SECONDARY", "AXIAL"]
        ds.SpecificCharacterSet = "ISO_IR 192"
        ds.SamplesPerPixel, ds.PhotometricInterpretation, ds.BitsAllocated = 1, "MONOCHROME2", 16
        ds.PatientName, ds.PatientID = "PyRadiomics", case
        ds.StudyDescription = "PyRadiomics reference CT"
        ds.SeriesDescription = f"PyRadiomics · {case}"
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


def test_reference_series_preserves_exportable_source_identity(tmp_path):
    image = np.zeros((2, 4, 4), dtype=np.int16)
    for case in ("lung1", "lung2"):
        write_reference_series(tmp_path / case, image, np.eye(4), case)
    instances = [pydicom.dcmread(path, stop_before_pixels=True)
                 for path in sorted(tmp_path.glob("*/*.dcm"))]
    for first, second in (instances[:2], instances[2:]):
        assert first.FrameOfReferenceUID.is_valid
        assert first.FrameOfReferenceUID == second.FrameOfReferenceUID
        assert first.SeriesInstanceUID == second.SeriesInstanceUID
        assert all(field in first for field in (
            "PatientBirthDate", "PatientSex", "StudyID", "StudyDate", "StudyTime", "SeriesNumber"))
    assert instances[0].FrameOfReferenceUID != instances[2].FrameOfReferenceUID
    assert len({ds.SOPInstanceUID for ds in instances}) == len(instances)
    assert all(ds.SOPInstanceUID == ds.file_meta.MediaStorageSOPInstanceUID for ds in instances)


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
    assert not panel.importError, panel.statusMessage
    dismiss_import_result(window, panel)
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
    # Show the reference lesion in the three planes for visual comparison with its report.
    tab._handle_crosshair_center_change_requested(selected["region"].center)
    wait_until(lambda: not any(v.render_pending for v in tab.viewports_by_id.values()), timeout=10000)
    assert window.grabWindow().save(str(tmp_path / f"{case}-mpr.png"))
    click(window, find(window, "ctAiOpen_radiomics"))
    click(window, find(window, "ctAiConfirmMask"))
    click(window, find(window, "ctAiAnalyze"))
    wait_until(lambda: not app.ctAnalysisController.activeTool, timeout=120000)
    rows = find(window, "ctAnalysisRows")
    assert rows.property("count") == 14, app.ctAnalysisController.statusMessage
    panel = find(window, "ctRadiomicsPanel")
    captions = {item.property("text") for item in descendants(panel) if item.isVisible()
                and isinstance(item.property("text"), str)}
    assert {"特征", "数值", "单位", "形状", "一阶灰度统计"} <= captions
    assert not any(t.startswith("original_") or "PyRadiomics 标识" in t for t in captions)
    dock = find(window, "rightPanel")
    assert panel.mapToScene(QPointF()).x() >= dock.mapToScene(QPointF()).x()
    assert window.grabWindow().save(str(tmp_path / f"{case}-table.png"))
    row = find(window, "radiomicsRow_original_shape_VoxelVolume")
    tip = row.findChild(QObject, "radiomicsHelp_original_shape_VoxelVolume")
    window.requestActivate()
    wait_until(window.isActive)
    move_pointer(window, row.mapToScene(QPointF(15, row.height()/2)).toPoint())
    wait_until(lambda: tip.property("visible"), timeout=5000)
    assert "体素数" in tip.property("text")
    move_pointer(window, dock.mapToScene(QPointF(5, 5)).toPoint())
    wait_until(lambda: not tip.property("visible"))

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
            rows.positionViewAtIndex(len(evidence), 5)  # ListView.Contain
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
    window.resize(1280, 720)
    wait_until(lambda: rows.property("contentHeight") > rows.height())
    header = find(window, "radiomicsValueHeading")
    heading_y = header.mapToScene(QPointF()).y()
    # Scroll to the end and verify the final value and sticky header are both visible.
    rows.positionViewAtEnd()
    last_cell = find(window, "radiomicsValue_original_glcm_JointEnergy")
    wait_until(lambda: 0 <= last_cell.mapToItem(rows, QPointF()).y()
               <= rows.height() - last_cell.height() + 1)
    assert header.mapToScene(QPointF()).y() == heading_y
    assert not warnings, warnings
    click(window, find(window, "ctAiBackToMask"))
