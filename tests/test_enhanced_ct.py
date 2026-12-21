"""Enhanced CT: frame addressing, HU, spatial groups and source fidelity."""
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pydicom
import pytest
from pydicom.uid import EnhancedCTImageStorage, LegacyConvertedEnhancedCTImageStorage, RLELossless, generate_uid
from PySide6.QtGui import QImage

from voxplane.core.ct import ct_series_error, ct_view_error
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.enhanced_frames import frame_metadata
from voxplane.core.export_images import frame_image
from voxplane.core.series_export import ExportRequest, export_series
from voxplane.core.volume_manager import VolumeManager, VolumeBuildError
from voxplane.core.series_thumbnail import read_series_thumbnail
from voxplane.model import WindowLevel
from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker
from test_enhanced_mr import item
from test_mr import mr_dataset
from test_dicom_tags import qt_app, wait_until


def enhanced_ct_dataset():
    d = mr_dataset(np.arange(64).reshape(8, 8))
    d.SOPClassUID = d.file_meta.MediaStorageSOPClassUID = EnhancedCTImageStorage
    d.Modality, d.SeriesDescription = 'CT', 'Synthetic Enhanced CT'
    for key in ('ImagePositionPatient', 'ImageOrientationPatient', 'PixelSpacing', 'SliceThickness',
                'RepetitionTime', 'EchoTime', 'FlipAngle', 'MagneticFieldStrength',
                'RescaleSlope', 'RescaleIntercept'):
        delattr(d, key)
    d.SharedFunctionalGroupsSequence = [item(
        PixelMeasuresSequence=[item(PixelSpacing=[.7, .8], SliceThickness=2)],
        PlaneOrientationSequence=[item(ImageOrientationPatient=[1, 0, 0, 0, 1, 0])],
        CTImageFrameTypeSequence=[item(FrameType=['ORIGINAL', 'PRIMARY', 'AXIAL', 'NONE'],
                                      PixelPresentation='MONOCHROME', VolumetricProperties='VOLUME')],
        CTReconstructionSequence=[item(ConvolutionKernel='B30', ReconstructionAlgorithm='FILTER_BACK_PROJ')])]
    d.DimensionIndexSequence = [item(DimensionIndexPointer=tag, FunctionalGroupPointer=0x00209111)
                                for tag in (0x00209057, 0x00209128)]
    frames, pixels = [], []
    for t in (1, 2):
        for z in (2, 0, 1):
            f = len(frames)
            frames.append(item(
                FrameContentSequence=[item(StackID='1', InStackPositionNumber=z+1,
                                           TemporalPositionIndex=t, DimensionIndexValues=[z+1, t])],
                PlanePositionSequence=[item(ImagePositionPatient=[10, 20, 2*z])],
                PixelValueTransformationSequence=[item(RescaleSlope=.5+f/4, RescaleIntercept=-1024+f, RescaleType='HU')],
                FrameVOILUTSequence=[item(WindowCenter=40+f, WindowWidth=400+f)],
                CTExposureSequence=[item(XRayTubeCurrentInmA=100.5+f)],
                CTXRayDetailsSequence=[item(KVP=120)]))
            pixels.append(np.arange(64, dtype=np.int16).reshape(8, 8)+100*f)
    d.NumberOfFrames = len(frames)
    d.PerFrameFunctionalGroupsSequence = frames
    d.PixelData = np.stack(pixels).tobytes()
    return d


def save_and_scan(tmp_path, d=None):
    d = enhanced_ct_dataset() if d is None else d
    path = tmp_path / 'enhanced-ct.dcm'
    d.save_as(path, enforce_file_format=True)
    return path, list(DicomFolderScanner().scan_files([path], folder=tmp_path, can_publish=lambda: False))[-1]


@pytest.mark.parametrize('storage,compressed', [(EnhancedCTImageStorage, False),
    (LegacyConvertedEnhancedCTImageStorage, False), (EnhancedCTImageStorage, True)])
def test_enhanced_ct_pixels_windows_geometry_and_volumes(tmp_path, storage, compressed):
    d = enhanced_ct_dataset()
    d.SOPClassUID = d.file_meta.MediaStorageSOPClassUID = storage
    raw = d.pixel_array.copy()
    if compressed:
        d.compress(RLELossless, generate_instance_uid=False)
    path, snapshot = save_and_scan(tmp_path, d)
    assert snapshot.dicom_file_count == 1 and len(snapshot.series) == 2
    for record in snapshot.series:
        assert record.supports_four_d and record.phase_identifiers == (1, 2)
        assert record.initial_phase_identifier == record.instances[0].phase_value("TemporalPositionIndex")
        for phase in record.phases:
            actual = VolumeManager().get_or_build(record, phase.phase_identifier).modality_pixels
            for z, instance in enumerate(phase.instances):
                f = instance.frame_index
                np.testing.assert_allclose(actual[z], raw[f]*(.5+f/4)-1024+f)
    loader = DicomLoader()
    identities = []
    for series in snapshot.series:
        assert not ct_series_error(series, volume=True)
        assert [i.image_position_patient[2] for i in series.instances] == [0, 2, 4]
        volume = VolumeManager().get_or_build(series)
        assert (volume.geometry.row_spacing, volume.geometry.column_spacing, volume.geometry.slice_spacing) == (.7, .8, 2)
        for z, instance in enumerate(series.instances):
            f = instance.frame_index
            identities.append(instance.frame_identity)
            metadata, pixels = loader.read_frame(path, f)
            expected = raw[f]*(.5+f/4)-1024+f
            np.testing.assert_array_equal(pixels, expected)
            np.testing.assert_array_equal(volume.modality_pixels[z], expected)
            rendered = loader.load_dataset(metadata, None, False, modality_pixels=pixels)
            assert rendered.pixel_value_meta.unit == 'HU'
            assert rendered.window == WindowLevel(40+f, 400+f)
            assert rendered.instance_meta.frame_index == f
            assert rendered.instance_meta.tube_current_ma == 100.5+f
            assert rendered.instance_meta.kvp == 120
        assert not read_series_thumbnail(path, series.instances[1].frame_index).isNull()
    assert len(set(identities)) == 6
    with pytest.raises(ValueError):
        loader.read_frame(path)
    assert 'ImagePositionPatient' not in d


@pytest.mark.parametrize('defect', ['count', 'position', 'dimension', 'spacing', 'orientation',
                                   'cardinality', 'color', 'supplemental'])
def test_invalid_frames_remain_tag_accessible(tmp_path, defect):
    d = enhanced_ct_dataset()
    frame = d.PerFrameFunctionalGroupsSequence[1]
    if defect == 'count': d.NumberOfFrames = 7
    if defect == 'position': del frame.PlanePositionSequence
    if defect == 'dimension': frame.FrameContentSequence[0].DimensionIndexValues = [1]
    if defect == 'spacing': d.SharedFunctionalGroupsSequence[0].PixelMeasuresSequence[0].PixelSpacing = [0, .8]
    if defect == 'orientation': d.SharedFunctionalGroupsSequence[0].PlaneOrientationSequence[0].ImageOrientationPatient = [0]*6
    if defect == 'cardinality': frame.CTExposureSequence.append(item(XRayTubeCurrentInmA=2))
    if defect == 'color': d.PhotometricInterpretation = 'RGB'
    if defect == 'supplemental': d.SharedFunctionalGroupsSequence[0].CTImageFrameTypeSequence[0].PixelPresentation = 'COLOR'
    _, snapshot = save_and_scan(tmp_path, d)
    assert snapshot.dicom_file_count == 1 and len(snapshot.series) == 1
    series = snapshot.series[0]
    assert ct_view_error(series, '2d')
    assert ct_view_error(series, 'mpr')
    assert not ct_view_error(series, 'tag')
    with pytest.raises(VolumeBuildError): VolumeManager().get_or_build(series)


@pytest.mark.parametrize("bad_attribute", ["missing-slope", "zero-slope", "projection"])
def test_enhanced_ct_uses_normalized_frame_calibration_and_eligibility(tmp_path, bad_attribute):
    d = enhanced_ct_dataset()
    # A stale top-level transform must never rescue an invalid frame.
    d.RescaleSlope, d.RescaleIntercept, d.RescaleType = 1, 0, "HU"
    for index, group in enumerate(d.PerFrameFunctionalGroupsSequence):
        transform = group.PixelValueTransformationSequence[0]
        transform.RescaleType = "hu" if index % 2 else "HU"
        transform.RescaleIntercept = 0
    bad_group = d.PerFrameFunctionalGroupsSequence[1]
    if bad_attribute == "missing-slope":
        del bad_group.PixelValueTransformationSequence[0].RescaleSlope
    elif bad_attribute == "zero-slope":
        bad_group.PixelValueTransformationSequence[0].RescaleSlope = 0
    else:
        from copy import deepcopy
        shared = d.SharedFunctionalGroupsSequence[0]
        for group in d.PerFrameFunctionalGroupsSequence:
            group.CTImageFrameTypeSequence = deepcopy(shared.CTImageFrameTypeSequence)
        del shared.CTImageFrameTypeSequence
        bad_group.CTImageFrameTypeSequence = [item(FrameType=["ORIGINAL", "PRIMARY", "SCOUT", "NONE"])]
    path, snapshot = save_and_scan(tmp_path, d)
    assert len(snapshot.series) == (3 if bad_attribute == "projection" else 2)
    for series in snapshot.series:
        assert not ct_view_error(series, "2d")
        for instance in series.instances:
            assert instance.ct_hu_supported == (instance.frame_index != 1)
        if any(instance.frame_index == 1 for instance in series.instances):
            assert ct_view_error(series, "mpr")
            with pytest.raises(VolumeBuildError):
                VolumeManager().get_or_build(series)
        elif len(series.instances) == 3:
            assert VolumeManager().get_or_build(series).pixel_value_meta.unit == "HU"
    loader = DicomLoader()
    metadata, pixels = loader.read_frame(path, 1)
    result = loader.load_dataset(metadata, None, False, modality_pixels=pixels)
    if bad_attribute != "projection":
        np.testing.assert_array_equal(result.modality_pixel, d.pixel_array[1])
        assert result.pixel_value_meta.unit == "a.u." and np.ptp(result.image) > 0


@pytest.mark.parametrize('kind', ['unknown-dimension', 'kernel', 'stack'])
def test_nonspatial_dimensions_never_become_slices(tmp_path, kind):
    d = enhanced_ct_dataset()
    if kind == 'kernel':
        del d.SharedFunctionalGroupsSequence[0].CTReconstructionSequence
    for f, group in enumerate(d.PerFrameFunctionalGroupsSequence):
        content = group.FrameContentSequence[0]
        content.TemporalPositionIndex = 1
        content.DimensionIndexValues = [int(content.InStackPositionNumber), 1]
        if kind == 'unknown-dimension': content.DimensionIndexValues[1] = f//3+1
        if kind == 'kernel': group.CTReconstructionSequence = [item(ConvolutionKernel='B30' if f<3 else 'B70')]
        if kind == 'stack': content.StackID = str(f//3+1)
    if kind == 'unknown-dimension': d.DimensionIndexSequence[1].DimensionIndexPointer = 0x00189360
    _, snapshot = save_and_scan(tmp_path, d)
    assert sorted(len(s.instances) for s in snapshot.series) == [3, 3]


def test_duplicate_positions_allow_2d_but_block_volume(tmp_path):
    d = enhanced_ct_dataset()
    d.PerFrameFunctionalGroupsSequence[1].PlanePositionSequence[0].ImagePositionPatient = [10, 20, 4]
    _, snapshot = save_and_scan(tmp_path, d)
    invalid = next(s for s in snapshot.series if s.instances[0].phase_value('TemporalPositionIndex') == 1)
    assert not ct_view_error(invalid, '2d') and ct_view_error(invalid, 'mpr')
    with pytest.raises(VolumeBuildError): VolumeManager().get_or_build(invalid)


def test_incremental_import_and_multiple_objects_keep_source_frames(tmp_path):
    d = enhanced_ct_dataset()
    raw = d.pixel_array
    paths = []
    for n, indices in enumerate(([0, 3], [1, 2, 4, 5])):
        part = deepcopy(d)
        part.SOPInstanceUID = part.file_meta.MediaStorageSOPInstanceUID = generate_uid()
        part.NumberOfFrames = len(indices)
        part.PerFrameFunctionalGroupsSequence = [d.PerFrameFunctionalGroupsSequence[i] for i in indices]
        part.PixelData = raw[indices].tobytes()
        path = tmp_path/f'part{n}.dcm'; part.save_as(path, enforce_file_format=True); paths.append(path)
    scanner = DicomFolderScanner()
    partial = list(scanner.scan_files(paths[:1], folder=tmp_path))[-1]
    full = list(scanner.scan_files(paths+paths, folder=tmp_path))[-1]
    assert {s.series_instance_uid for s in partial.series} == {s.series_instance_uid for s in full.series}
    assert full.dicom_file_count == 2 and sorted(len(s.instances) for s in full.series) == [3, 3]
    worker = DicomScanWorker(paths, base_series={s.series_instance_uid:s for s in partial.series})
    merged = worker._merge_snapshot(full)
    assert sorted(len(s.instances) for s in merged.series) == [3, 3]
    for s in merged.series: assert not ct_series_error(s, volume=True)


def test_export_selected_frames_and_complete_original_object(qt_app, tmp_path):
    d = enhanced_ct_dataset()
    path, snapshot = save_and_scan(tmp_path, d)
    series = snapshot.series[0]
    refs = tuple((i.path, i.frame_index) for i in series.instances)
    request = ExportRequest(tuple(i.path for i in series.instances), tmp_path/'exports', 'png', True, refs)
    result = export_series(request)
    assert result.file_count == 3
    for _, f in refs:
        assert QImage(str(result.directory/f'instance-000001-frame-{f+1:06d}.png')) == frame_image(d.pixel_array[f], d, f)
    copied = export_series(replace(request, format='dicom', anonymous=False))
    assert copied.file_count == 1 and next(copied.directory.glob('*.dcm')).read_bytes() == path.read_bytes()
    anon = export_series(replace(request, format='dicom'))
    exported = pydicom.dcmread(next(anon.directory.glob('*.dcm')))
    np.testing.assert_array_equal(exported.pixel_array, d.pixel_array)
    assert exported.NumberOfFrames == 6 and str(exported.PatientName) != str(d.PatientName)
    rescanned = list(DicomFolderScanner().scan(anon.directory))[-1]
    assert sorted(len(s.instances) for s in rescanned.series) == [3, 3]


@pytest.mark.parametrize("legacy", [False, True])
def test_classic_stack_keeps_tab_and_marks_with_enhanced_ct_peers(qt_app, tmp_path, legacy):
    from hashlib import sha256
    from PySide6.QtCore import QUrl
    from test_source_integrity import scanned_ct
    from test_workspace_persistence import draw_length
    from test_workspace_integrity import finish

    classic = scanned_ct(tmp_path)
    first = classic.instances[0]
    enhanced = enhanced_ct_dataset()
    enhanced.SpecificCharacterSet = "ISO_IR 192"
    enhanced.PatientName, enhanced.PatientID = first.patient_name, first.patient_id
    enhanced.SeriesInstanceUID = classic.series_instance_uid
    enhanced.StudyInstanceUID = classic.study_instance_uid
    enhanced.FrameOfReferenceUID = first.frame_of_reference_uid
    extra = tmp_path / "extra.dcm"
    enhanced.save_as(extra, enforce_file_format=True)
    uid = classic.series_instance_uid
    app = AppController(DicomImageProvider(), settings_path=False)
    panel, ws = app.panelController, app.workspaceController
    try:
        paths = [i.path for i in classic.instances]
        if legacy:
            paths.append(extra)
        snapshot = list(DicomFolderScanner().scan_files(paths, folder=tmp_path, can_publish=lambda: False))[-1]
        if legacy:
            # Reproduce the historical group ID independently of the current scanner.
            key = (str(pydicom.uid.CTImageStorage), (), (), False)
            digest = sha256((uid + repr(key)).encode()).digest()[:16]
            uid = "2.25." + str(int.from_bytes(digest, "big"))
            snapshot = replace(snapshot, series=[
                replace(s, series_instance_uid=uid) if s.instances[0].frame_index is None else s
                for s in snapshot.series])
        assert panel.update_series_session(snapshot)
        panel._update_series_record(snapshot)
        panel.openSeriesView(uid, "2d")
        view = ws.activeViewport
        wait_until(lambda: view.loadState == "ready" and not view.render_pending)
        mark = draw_length(view)
        if not legacy:
            assert panel.importUrls([QUrl.fromLocalFile(str(extra))])
            wait_until(lambda: not panel.scanning and not view.render_pending)
            assert not panel.importError
        doc = app.workspaceDocumentController
        path = tmp_path / "mixed.voxworkspace"
        assert doc.save_to(path)
        finish(doc)
        assert doc.restore_from(path)
        finish(doc)
        restored = ws.activeViewport
        wait_until(lambda: restored.loadState == "ready" and not restored.render_pending)
        assert restored.viewport_config.series_uid == uid
        assert restored._measure_controller._measurements[mark].sop_instance_uid == first.sop_instance_uid
        # An additional classic slice must extend the restored group, not create another copy.
        incoming = pydicom.dcmread(classic.instances[-1].path)
        incoming.SOPInstanceUID = incoming.file_meta.MediaStorageSOPInstanceUID = generate_uid()
        incoming.InstanceNumber, incoming.ImagePositionPatient = 14, [0, 0, 6]
        fourth = tmp_path / "fourth.dcm"
        incoming.save_as(fourth, enforce_file_format=True)
        assert panel.importUrls([QUrl.fromLocalFile(str(fourth))])
        wait_until(lambda: not panel.scanning and not restored.render_pending)
        assert not panel.importError, panel.statusMessage
        records = app._series_catalog.snapshot()
        assert sorted(len(s.instances) for s in records.values()) == [3, 3, 4]
        assert len({(i.path, i.frame_index) for s in records.values() for i in s.instances}) == 10
        assert len(panel.seriesItems) == 3 and restored.sliceCount == 4
        assert records[uid].instances[-1].path == fourth
        assert all(i.series_instance_uid == classic.series_instance_uid for i in records[uid].instances)
        assert restored._measure_controller._measurements[mark].sop_instance_uid == first.sop_instance_uid
    finally:
        app.shutdown()


def test_ct_views_and_workspace_restore_frame_indices(qt_app, tmp_path):
    _, snapshot = save_and_scan(tmp_path)
    app = AppController(DicomImageProvider(), settings_path=tmp_path/'settings.json')
    try:
        app.panelController.update_series_session(snapshot); app.panelController._update_series_record(snapshot)
        series = snapshot.series[0]
        app.workspaceController.createTab(series.series_instance_uid, 'Enhanced CT', '2d')
        view = app.workspaceController.activeViewport
        wait_until(lambda: view.loadState == 'ready')
        view.setSliceIndex(2)
        wait_until(lambda: view._frame_meta.slice_index == 2)
        assert view._frame_meta.pixel_value_meta.unit == 'HU'
        manager = app.workspaceDocumentController
        path = tmp_path/'ct.voxworkspace'
        assert manager.save_to(path); wait_until(lambda: not manager.busy)
        assert manager.restore_from(path); wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        assert app.workspaceController.activeViewport.sliceIndex == 2
        app.workspaceController.createTab(series.series_instance_uid, 'Enhanced CT MPR', 'mpr')
        tab = app.workspaceController.activeTab
        wait_until(lambda: all(v.loadState == 'ready' for v in tab.viewports_by_id.values()))
        app.workspaceController.createTab(series.series_instance_uid, 'Enhanced CT 3D', '3d')
        wait_until(lambda: app.workspaceController.activeViewport.loadState == 'ready')
    finally:
        app.shutdown()


def test_shared_only_single_frame_and_top_level_cannot_mask_missing_groups(tmp_path):
    d = enhanced_ct_dataset()
    raw = d.pixel_array[:1].copy()
    shared = d.SharedFunctionalGroupsSequence[0]
    for element in d.PerFrameFunctionalGroupsSequence[0]: shared.add(deepcopy(element))
    del d.PerFrameFunctionalGroupsSequence
    d.NumberOfFrames = 1
    d.PixelData = raw.tobytes()
    path, snapshot = save_and_scan(tmp_path, d)
    assert len(snapshot.series) == 1 and not ct_view_error(snapshot.series[0], '2d')
    assert ct_view_error(snapshot.series[0], 'mpr')
    metadata, pixels = DicomLoader().read_frame(path, 0)
    np.testing.assert_array_equal(pixels, raw[0]*.5-1024)
    del shared.PlanePositionSequence
    d.ImagePositionPatient = [0, 0, 0]  # Invalid top-level fallback must not hide the defect.
    _, snapshot = save_and_scan(tmp_path, d)
    assert ct_view_error(snapshot.series[0], '2d')


def test_unsupported_ct_cannot_enter_compare(qt_app, tmp_path):
    from voxplane.core.compare import supports_compare
    d = enhanced_ct_dataset()
    d.SharedFunctionalGroupsSequence[0].CTImageFrameTypeSequence[0].PixelPresentation = 'COLOR'
    _, snapshot = save_and_scan(tmp_path, d)
    assert not supports_compare(snapshot.series[0])
    app = AppController(DicomImageProvider(), settings_path=tmp_path/'settings.json')
    try:
        app.panelController.update_series_session(snapshot); app.panelController._update_series_record(snapshot)
        uid = snapshot.series[0].series_instance_uid
        assert app.panelController.seriesViewError(uid, '2d')
        app.workspaceController.createTab(uid, 'Unsupported CT', '2d')
        assert app.workspaceController.activeTab is not None
        wait_until(lambda: app.workspaceController.activeLoadState.status == "error")
        assert app.workspaceController.activeLoadState.errorMessage
        assert not app.exportController.canExportPng
        app.workspaceController.createTab(uid, 'Source tags', 'tag')
        assert app.workspaceController.activeTab is not None
    finally:
        app.shutdown()


@pytest.mark.parametrize("token, expected", [
    ("MGML", "mg/mL"), ("PCT", "%"), ("HU_MOD", "HU_MOD"), ("10^-2MGML", "10^-2MGML"),
    ("EDW", "EDW"), ("Z_EFF", "Z_EFF"), ("US", "a.u."),
])
def test_ct_source_to_research_csv_retains_value_and_unit(tmp_path, token, expected):
    import csv
    from io import StringIO
    from voxplane.qt_export.workspace_results import research_csv

    d = enhanced_ct_dataset()
    for f in d.PerFrameFunctionalGroupsSequence:
        p = f.PixelValueTransformationSequence[0]
        p.RescaleType, p.RescaleSlope, p.RescaleIntercept = token, .25, 3
    d.SharedFunctionalGroupsSequence[0].CTImageFrameTypeSequence[0].FrameType = [
        "DERIVED", "PRIMARY", "AXIAL", "NONE"]
    path, _ = save_and_scan(tmp_path, d)
    loader = DicomLoader()
    meta, pixels = loader.read_frame(path, 0)
    result = loader.load_dataset(meta, None, False, modality_pixels=pixels)
    mean = float(result.modality_pixel.mean())
    row = dict(type="roi", status="ready", features={}, feature_units={}, _mask_id="",
               study="S", series="A", result_id="R", revision=1, view="stack",
               slice=0, phase=1, version="1", unit=result.pixel_value_meta.unit, mean=mean)
    exported = next(csv.DictReader(StringIO(research_csv([row]).decode("utf-8-sig"))))
    assert float(exported["mean"]) == 31.5 * .25 + 3
    assert exported["unit"] == result.pixel_value_meta.unit == expected
    assert result.pixel_value_meta.source_unit == token


@pytest.mark.parametrize("problem", ["stale", "wrong_group", "overflow", "two_functions"])
def test_invalid_or_misplaced_ct_mapping_cannot_replace_declared_values(tmp_path, problem):
    d = enhanced_ct_dataset()
    for f in d.PerFrameFunctionalGroupsSequence:
        p = f.PixelValueTransformationSequence[0]
        p.RescaleType = "US"
        mapping = item(RealWorldValueFirstValueMapped=0, RealWorldValueLastValueMapped=63,
                       RealWorldValueSlope=2., RealWorldValueIntercept=1.,
                       MeasurementUnitsCodeSequence=[item(CodeValue="mg/mL", CodingSchemeDesignator="UCUM",
                                                          CodeMeaning="Concentration")])
        if problem == "stale":
            d.RealWorldValueMappingSequence = [mapping]
        elif problem == "wrong_group":
            f.PlanePositionSequence[0].RealWorldValueMappingSequence = [mapping]
        else:
            if problem == "overflow":
                mapping.RealWorldValueSlope = 1e40
            else:
                mapping.RealWorldValueLUTData = list(range(64))
            f.RealWorldValueMappingSequence = [mapping]
    path, _ = save_and_scan(tmp_path, d)
    loader = DicomLoader()
    header, values = loader.read_frame(path, 0)
    with np.errstate(over="raise", invalid="raise"):
        frame = loader.load_dataset(header, None, False, modality_pixels=values)
    assert frame.pixel_value_meta.unit == "a.u."
    if problem in ("overflow", "two_functions"):
        assert frame.pixel_value_meta.warning
    np.testing.assert_array_equal(frame.modality_pixel, np.arange(64).reshape(8, 8) * .5 - 1024)


def test_non_hu_cursor_preserves_small_signed_nonzero_measurements():
    from types import SimpleNamespace
    from voxplane.model import PixelValueMeta
    from voxplane.ui.controller.viewport.controller.cursor_controller import CursorController
    controller = CursorController(SimpleNamespace(
        series_meta=SimpleNamespace(modality="CT", supports_ct_analysis=False)))
    controller.set_pixel_value_meta(PixelValueMeta(unit="mg/mL"))
    for value in (.03671, -.00205, .000000125, 2.3456):
        controller.updatePosition(0, 0, value)
        assert float(controller.cursorInfo["value"]) == pytest.approx(value, rel=1e-5)
        assert controller.cursorInfo["unit"] == "mg/mL"


@pytest.mark.parametrize("different", [True, False])
def test_enhanced_energy_never_disappears_in_frame_flattening(tmp_path, different):
    d = enhanced_ct_dataset()
    d.MultienergyCTAcquisition = "YES"
    group = d.SharedFunctionalGroupsSequence[0]
    group.CTImageFrameTypeSequence[0].FrameType = ["DERIVED", "PRIMARY", "VOLUME", "NONE", "VMI"]
    for f in d.PerFrameFunctionalGroupsSequence:
        time = f.FrameContentSequence[0].TemporalPositionIndex
        kev = (time if different else 1) * 40.
        f.MultienergyCTCharacteristicsSequence = [item(MonoenergeticEnergyEquivalent=kev)]
    _, snapshot = save_and_scan(tmp_path, d)
    assert len(snapshot.series) == 2
    for record in snapshot.series:
        assert record.supports_four_d is (not different)
        assert not ct_view_error(record, "2d") and not ct_view_error(record, "mpr")
        volume = VolumeManager().get_or_build(record)
        assert volume.pixel_value_meta.unit == "HU"


def test_independent_ct_measurement_survives_invalid_display_transform(tmp_path):
    d = enhanced_ct_dataset()
    for f in d.PerFrameFunctionalGroupsSequence:
        del f.PixelValueTransformationSequence[0].RescaleSlope
        f.RealWorldValueMappingSequence = [item(
            RealWorldValueSlope=.5, RealWorldValueIntercept=-20,
            RealWorldValueFirstValueMapped=0, RealWorldValueLastValueMapped=63,
            MeasurementUnitsCodeSequence=[item(CodeValue="mg/mL", CodingSchemeDesignator="UCUM",
                                              CodeMeaning="Concentration")])]
    d.PixelPaddingValue = 1
    path, scan = save_and_scan(tmp_path, d)
    loader = DicomLoader()
    header, pixels = loader.read_frame(path, 0)
    result = loader.load_dataset(header, None, False, modality_pixels=pixels)
    expected = np.arange(64, dtype=np.float32).reshape(8, 8)
    expected[0, 1] = np.nan
    np.testing.assert_equal(result.window_pixels, expected)
    np.testing.assert_equal(result.modality_pixel, expected * .5 - 20)
    assert result.pixel_value_meta.unit == "mg/mL" and result.pixel_value_meta.ct_unit_basis == "rwvm"
    assert all(ct_view_error(s, "mpr") for s in scan.series)
