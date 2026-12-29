from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import pydicom
from pydicom.uid import CTImageStorage, generate_uid

from test_pet_2d import _pet_dataset, _write_dataset
from voxplane.core.dicom_scanner import _read_instance, _build_series_record
from voxplane.core.pet_reconstruction import PetReconstructor
from voxplane.core.pet_fusion import (transformed_volume, blend_pet_ct, rigid_matrix,
    registration_from_parameters, registration_document, load_registration_document)
from voxplane.core.volume_manager import VolumeManager
from voxplane.core.mpr_reslicer import MprReslicer
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.model import DicomFolderScanSnapshot
from voxplane.model import RenderFailure, WindowLevel, MprPlane, MprFrame
from voxplane.model.render_models import PetBatchRenderRequest
from test_measurement_qml import qt_app
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.ui.dicom_image_provider import DicomImageProvider


def test_workspace_batch_lifecycle(qt_app, paired_series, monkeypatch):
    catalog, ct, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    requests = []
    workspace.renderRequested.connect(requests.append)
    workspace.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    assert len(requests) == 1
    tab = next(iter(workspace._tab_dict.values()))
    renderer = PetReconstructor(catalog, VolumeManager())
    tab.handleRenderResult(renderer.render(requests[-1]))
    assert tab.ready
    assert len(tab.viewports_by_id) == 4
    assert tab.petController.petActiveUnitId == "suvbw"
    tab.petController.setPetUnit("kbqml")
    assert tab.petController.petUnitPending
    assert tab.petController.petActiveUnitId == "suvbw"
    tab.handleRenderResult(renderer.render(requests[-1]))
    assert tab.petController.petActiveUnitId == "kbqml"
    assert tab.petController.petControlUpper == 15
    tab.activeViewport.apply_zoom(2.)
    tab.activeViewport.applyTransformAction("rotate:cw90")
    linked = [v for v in tab.viewports_by_id.values() if v.viewportRole != "mip"]
    assert {v.zoom for v in linked} == {2.}
    assert len({v.rotationDegrees for v in linked}) == 1
    tab.activeViewport.apply_slice_index(0)
    tab.handleRenderResult(renderer.render(requests[-1]))
    assert len({v._plane_geometry for v in linked}) == 1
    tab.setPlane("coronal")
    tab.handleRenderResult(renderer.render(requests[-1]))
    assert {v.viewportType for v in tab.viewports_by_id.values() if v.viewportRole != "mip"} == {"coronal"}
    tab.setRegistrationActive(True)
    tab.setRegistrationParameter(0, 2.)
    tab.handleRenderResult(renderer.render(requests[-1]))
    assert tab.matrix[0, 3] == 2.
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Close)
    workspace.closeTab(tab._tab_config.tab_id)


@pytest.fixture
def paired_series(tmp_path, request):
    study, reference = generate_uid(), generate_uid()
    records = []
    for modality in ("CT", "PT"):
        uid = generate_uid()
        instances = []
        for z in range(3):
            pixels = np.zeros((4, 4), dtype=np.uint16)
            pixels[1, 2] = (z + 1) * 1000
            ds = _pet_dataset(pixels)
            ds.Modality = modality
            ds.PatientWeight = getattr(request, 'param', ds.PatientWeight)
            ds.StudyInstanceUID = study
            ds.SeriesInstanceUID = uid
            ds.FrameOfReferenceUID = reference
            ds.ImagePositionPatient = [0, 0, z * 2]
            ds.InstanceNumber = z + 1
            if modality == "PT":
                ds.SeriesType = ["WHOLE BODY", "IMAGE"]
                ds.SeriesDate = "20240101"
                ds.SeriesTime = "130000"
                ds.AcquisitionDateTime = f"2024010113{z * 10:02d}00"
            if modality == "CT":
                ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
                ds.SOPClassUID = CTImageStorage
                ds.file_meta.MediaStorageSOPClassUID = CTImageStorage
            path = _write_dataset(ds, tmp_path / f"{modality}-{z}.dcm")
            instances.append(_read_instance(path))
        records.append(_build_series_record(instances))
    catalog = SeriesCatalog()
    catalog.update(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records))
    return catalog, records[0], records[1]


@pytest.mark.parametrize("issue", ["between_beds", "different_starts"])
def test_inconsistent_whole_body_reference_downgrades_all_beds_and_volume(paired_series, issue):
    from voxplane.model import StackRenderRequest
    from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker

    catalog, ct, pet = paired_series
    instances = []
    for z, instance in enumerate(pet.instances):
        ds = pydicom.dcmread(instance.path)
        ds.SeriesTime = "130500" if issue == "between_beds" else f"13{z * 10:02d}00"
        _write_dataset(ds, instance.path)
        instances.append(_read_instance(instance.path))
    pet = _build_series_record(instances)
    catalog.update(DicomFolderScanSnapshot(pet.first_file.parent, 6, 6, 0, [ct, pet]))
    volumes = VolumeManager()
    worker = DicomRenderWorker(catalog, volumes)
    results = []
    worker.render_finished.connect(results.append)
    for z in range(3):
        worker.handleRenderRequest(StackRenderRequest(
            request_id=f"bed-{z}", viewport_id="stack", series_uid=pet.series_instance_uid,
            slice_index=z, window=None, inverted=False, value_unit="suvbw",
        ))
    assert len(results) == 3
    for z, result in enumerate(results):
        assert result.frame_meta.pixel_value_meta.unit == "Bq/ml"
        assert result.frame_meta.pixel_value_meta.warning
        assert result.modality_pixel[1, 2] == 1000 * (z + 1)
    volume = volumes.get_or_build(pet)
    assert volume.pixel_value_meta.unit == "Bq/ml"
    assert not next(o for o in volume.pixel_value_meta.unit_options if o.unit_id == "suvbw").available
    np.testing.assert_array_equal(volume.modality_pixels[:, 1, 2], [1000, 2000, 3000])


def test_fusion_reconstructs_linked_planes_and_mip(paired_series):
    catalog, ct, pet = paired_series
    renderer = PetReconstructor(catalog, VolumeManager())
    result = renderer.render(PetBatchRenderRequest(request_id="r", viewport_id="tab",
        series_uid=pet.series_instance_uid, ct_series_uid=ct.series_instance_uid,
        viewports=(("ct", "ct"), ("pet", "pet"), ("fusion", "fusion"), ("mip", "mip"))))
    assert len(result.frames) == 4
    assert result.frames[2].image.shape[-1] == 3
    assert result.frames[1].frame_meta.pixel_value_meta.unit == "SUVbw"
    assert result.frames[0].plane_geometry == result.frames[1].plane_geometry
    for displayed in result.frames:
        meta = displayed.frame_meta.instance_meta
        assert meta.instance_number is meta.sop_instance_uid is meta.frame_index is meta.slice_location is None
        assert meta.pixel_spacing == (displayed.plane_geometry.row_spacing, displayed.plane_geometry.column_spacing)
    assert np.nanmax(result.frames[3].modality_pixel) == pytest.approx(6)
    assert np.nanmax(result.frames[3].peak_positions[..., 2]) == pytest.approx(4)


@pytest.mark.parametrize("marked", ["CT", "PT", "both", "neither"])
def test_lossy_history_is_specific_to_the_displayed_pet_and_fusion_inputs(paired_series, marked):
    catalog, ct, pet = paired_series
    for series in (ct, pet):
        if marked in (series.modality, "both"):
            path = series.instances[-1].path
            data = pydicom.dcmread(path)
            data.LossyImageCompression = "01"
            data.save_as(path, enforce_file_format=True)
    renderer = PetReconstructor(catalog, VolumeManager())
    result = renderer.render(PetBatchRenderRequest(
        request_id="history", viewport_id="tab", series_uid=pet.series_instance_uid,
        ct_series_uid=ct.series_instance_uid,
        viewports=(("ct", "ct"), ("pet", "pet"), ("fusion", "fusion"), ("mip", "mip"))))
    flags = {f.viewport_id: f.frame_meta.instance_meta.lossy_history for f in result.frames}
    assert flags == {"ct": marked in ("CT", "both"), "pet": marked in ("PT", "both"),
                     "fusion": marked != "neither", "mip": marked in ("PT", "both")}


def test_padding_zero_weight_neighbour_does_not_poison_exact_sample():
    data = np.full((2, 2, 2), 5, dtype=np.float32)
    data[1, 1, 1] = np.nan
    zero = np.zeros((1, 1))
    assert MprReslicer._trilinear_sample(data, zero, zero, zero)[0, 0] == 5


def test_blending_preserves_ct_for_invalid_and_zero_pet():
    ct = np.array([[100, 150, 200]], dtype=np.uint8)
    pet = np.array([[255, 0, 255]], dtype=np.uint8)
    values = np.array([[np.nan, 0, 10]])
    rgb = blend_pet_ct(ct, pet, values, 1.)
    np.testing.assert_array_equal(rgb, [[[100]*3, [150]*3, [255]*3]])
    np.testing.assert_array_equal(blend_pet_ct(ct, pet, values, 0.), np.repeat(ct[..., None], 3, -1))


def test_mip_preview_is_bounded_and_does_not_replace_full_precision_cache(paired_series, monkeypatch):
    catalog, _, pet = paired_series
    volumes = VolumeManager()
    base = volumes.get_or_build(pet)
    z, y, x = np.indices((72, 140, 152), dtype=np.float32)
    pixels = np.exp(-((z-35)**2 + (y-70)**2 + (x-75)**2) / 30)
    volume = replace(base, modality_pixels=pixels, source_pixels=None, suv_pixels=None, fingerprint="large-preview",
        geometry=replace(base.geometry, slice_count=72, rows=140, columns=152))
    monkeypatch.setattr(volumes, "get_or_build", lambda series: volume)
    renderer = PetReconstructor(catalog, volumes)
    sample = renderer.reslicer._sample_plane
    calls = []
    def counted(*args, **kwargs):
        calls.append(True)
        return sample(*args, **kwargs)
    monkeypatch.setattr(renderer.reslicer, "_sample_plane", counted)
    request = PetBatchRenderRequest(request_id="preview", viewport_id="t",
        series_uid=pet.series_instance_uid, viewports=(("mip", "mip"),), preview=True)
    preview = renderer.render(request).frames[0]
    assert preview.preview
    assert max(preview.image.shape[:2]) <= 128
    assert 0 < len(calls) <= 64
    calls.clear()
    full = renderer.render(replace(request, request_id="full", preview=False)).frames[0]
    assert not full.preview and not calls  # Aligned grid borrows source planes directly.
    np.testing.assert_array_equal(full.modality_pixel, pixels[::-1].max(axis=1))
    expected = volume.geometry.voxel_to_patient @ [35., 70., 75., 1.]
    np.testing.assert_allclose(full.peak_positions[36, 75], expected[:3], atol=1e-5)
    assert not np.shares_memory(full.modality_pixel, pixels)
    assert max(full.image.shape[:2]) > 128
    for field, count in (("row_spacing", "rows"), ("column_spacing", "columns")):
        assert getattr(preview.plane_geometry, field) * getattr(preview.plane_geometry, count) == pytest.approx(
            getattr(full.plane_geometry, field) * getattr(full.plane_geometry, count))
    calls.clear()
    again = renderer.render(replace(request, request_id="full2", preview=False)).frames[0]
    assert not calls
    assert again.modality_pixel is full.modality_pixel
    assert again.peak_positions is full.peak_positions


def test_registration_rigid_direction_and_file_round_trip(paired_series):
    _, ct_series, pet_series = paired_series
    volumes = VolumeManager()
    ct, pet = volumes.get_or_build(ct_series), volumes.get_or_build(pet_series)
    pivot = np.array([2., 3., 4.])
    matrix = registration_from_parameters([10, -2, 3], [0, 0, 90], pivot)
    moved = transformed_volume(pet, matrix)
    np.testing.assert_allclose(moved.geometry.voxel_to_patient, matrix @ pet.geometry.voxel_to_patient, atol=1e-7)
    doc = registration_document(ct, pet, "ct-for", "pet-for", matrix, pivot)
    actual, actual_pivot = load_registration_document(doc, doc)
    np.testing.assert_array_equal(actual, matrix)
    np.testing.assert_array_equal(actual_pivot, pivot)
    with pytest.raises(ValueError, match="不匹配"):
        load_registration_document(dict(doc, petSeriesUID="wrong"), doc)
    with pytest.raises(ValueError, match="刚性"):
        rigid_matrix(np.diag([2, 1, 1, 1]))
    for invalid in (dict(doc, direction="CT_LPS_TO_PET_LPS"), dict(doc, ctGeometry="wrong"),
                    dict(doc, ctFrameOfReferenceUID="wrong"), dict(doc, version=2),
                    dict(doc, pivot=[float("nan"), 0, 0]), dict(doc, matrix=np.diag([-1, 1, 1, 1]).tolist()),
                    dict(doc, matrix=np.diag([1.00001, 1, 1, 1]).tolist()), [], None):
        with pytest.raises(ValueError):
            load_registration_document(invalid, doc)


def test_per_slice_quantification_and_global_fallback(paired_series):
    catalog, _, pet = paired_series
    ds = pydicom.dcmread(pet.instances[1].path)
    ds.RescaleSlope = 2
    ds.PatientWeight = 35
    ds.PixelPaddingValue = 0
    ds[0x00280120].VR = "US"
    _write_dataset(ds, pet.instances[1].path)
    volumes = VolumeManager()
    volume = volumes.get_or_build(pet)
    np.testing.assert_allclose(volume.modality_pixels[:, 1, 2], [2, 4, 6])
    np.testing.assert_allclose(volume.in_unit("kbqml").modality_pixels[:, 1, 2], [1, 4, 3])
    np.testing.assert_allclose(volume.in_unit("kbqml").in_unit("suvbw").modality_pixels,
                               volume.modality_pixels)
    assert np.isnan(volume.modality_pixels[1, 0, 0])
    assert "比例不同" in volume.pixel_value_meta.warning
    del ds.PatientWeight
    _write_dataset(ds, pet.instances[1].path)
    downgraded = volumes.get_or_build(pet)  # file changes invalidate decoded cache
    assert downgraded.pixel_value_meta.unit_id == "source"
    assert not next(o for o in downgraded.pixel_value_meta.unit_options if o.unit_id == "suvbw").available
    np.testing.assert_allclose(downgraded.modality_pixels[:, 1, 2], [1000, 4000, 3000])


@pytest.mark.parametrize("change", ["duplicate", "unequal", "offset", "orientation", "matrix", "reference", "nan", "color"])
def test_reconstruction_rejects_nonregular_geometry(paired_series, change):
    from voxplane.core.pet_fusion import fusion_series_error
    _, _, pet = paired_series
    i = pet.instances[1]
    edits = {
        "duplicate": dict(image_position_patient=(0., 0., 0.)),
        "unequal": dict(image_position_patient=(0., 0., 3.)),
        "offset": dict(image_position_patient=(1., 0., 2.)),
        "orientation": dict(image_orientation_patient=(0., 1., 0., 1., 0., 0.)),
        "matrix": dict(columns=5),
        "color": dict(samples_per_pixel=3),
        "reference": dict(frame_of_reference_uid="another"),
        "nan": dict(image_position_patient=(float("nan"), 0., 2.)),
    }
    invalid = replace(pet, instances=(pet.instances[0], replace(i, **edits[change]), pet.instances[2]))
    assert fusion_series_error(invalid)
    with pytest.raises((ValueError, RuntimeError)):
        VolumeManager().get_or_build(invalid)


def test_padding_normalized_interpolation_and_empty_support():
    a = np.full((2, 2, 2), np.nan, dtype=np.float32)
    a[0, 0, 0] = 7.
    p = np.full((1, 1), .5)
    assert MprReslicer._trilinear_sample(a, p, p, p)[0, 0] == 7
    a[:] = np.nan
    assert np.isnan(MprReslicer._trilinear_sample(a, p, p, p)).all()


@pytest.mark.parametrize("angles", [(0, 0, 90), (20, -30, 17)])
def test_different_grid_and_rigid_rotation_align_physical_marker(paired_series, angles):
    catalog, ct_record, pet_record = paired_series
    volumes = VolumeManager()
    ct, pet = volumes.get_or_build(ct_record), volumes.get_or_build(pet_record)
    ct_data = np.zeros((9, 9, 9), np.float32)
    ct_data[4, 6, 2] = 1000
    pet_data = np.zeros((5, 5, 5), np.float32)
    pet_data[2, 3, 1] = 10
    ct = replace(ct, modality_pixels=ct_data, fingerprint="ct-grid",
        geometry=replace(ct.geometry, slice_count=9, rows=9, columns=9, slice_spacing=1,
                         row_spacing=1, column_spacing=1, origin_patient=(-4., -4., -4.)))
    pet = replace(pet, modality_pixels=pet_data, fingerprint="pet-grid",
        geometry=replace(pet.geometry, slice_count=5, rows=5, columns=5, origin_patient=(-4., -4., -4.)))
    matrix = registration_from_parameters([10, -4, 3], angles, np.array([2., -1., 4.]))
    pet = transformed_volume(pet, np.linalg.inv(matrix))
    class Volumes:
        def get_or_build(self, record):
            return ct if record.modality == "CT" else pet
    renderer = PetReconstructor(catalog, Volumes())
    result = renderer.render(PetBatchRenderRequest(request_id="aligned", viewport_id="tab",
        series_uid=pet.series_uid, ct_series_uid=ct.series_uid,
        transform=tuple(matrix.ravel()), viewports=(("ct", "ct"), ("pet", "pet"))))
    fixed, moved = result.frames
    assert np.unravel_index(np.nanargmax(fixed.modality_pixel), fixed.modality_pixel.shape) == np.unravel_index(
        np.nanargmax(moved.modality_pixel), moved.modality_pixel.shape)
    assert np.nanmax(moved.modality_pixel) == pytest.approx(10.)


def test_mip_peak_and_intensity_reuses_samples(paired_series, monkeypatch):
    catalog, _, pet = paired_series
    # Peaks at two depths of the coronal projection; SUV changes their order.
    for z, instance in enumerate(pet.instances):
        ds = pydicom.dcmread(instance.path)
        values = np.zeros((4, 4), np.uint16)
        values[0, 2], values[3, 2] = (1000, 2000) if z == 1 else (0, 0)
        ds.PixelData = values.tobytes()
        _write_dataset(ds, instance.path)
    renderer = PetReconstructor(catalog, VolumeManager())
    request = PetBatchRenderRequest(request_id="mip", viewport_id="tab", series_uid=pet.series_instance_uid,
                                    viewports=(("axial", "a"), ("mip", "m")))
    result = renderer.render(request)
    assert np.nanmax(result.frames[1].modality_pixel) == pytest.approx(4)
    idx = np.unravel_index(np.nanargmax(result.frames[1].modality_pixel), result.frames[1].modality_pixel.shape)
    np.testing.assert_allclose(result.frames[1].peak_positions[idx], [4, 6, 2])
    def no_sample(*args, **kwargs):
        raise AssertionError("Display-only changes must reuse sampling")
    monkeypatch.setattr(renderer.reslicer, "_sample_plane", no_sample)
    display = renderer.render(replace(request, pet_window=WindowLevel(1, 2), pet_color_map="hotIron"))
    assert display.frames[1].image.shape[-1] == 3
    assert display.frames[1].modality_pixel is result.frames[1].modality_pixel


def test_mip_selects_maximum_in_requested_quantitative_domain(paired_series):
    catalog, _, pet = paired_series
    for z, instance in enumerate(pet.instances):
        ds = pydicom.dcmread(instance.path)
        ds.ImageOrientationPatient = [1, 0, 0, 0, 0, 1]
        ds.ImagePositionPatient = [0, -z*2, 0]
        ds.PatientWeight = 7 if z == 2 else 70
        _write_dataset(ds, instance.path)
    pet = _build_series_record([_read_instance(i.path) for i in pet.instances])
    catalog.update(DicomFolderScanSnapshot(pet.first_file.parent, 3, 3, 0, [pet]))
    renderer = PetReconstructor(catalog, VolumeManager())
    request = PetBatchRenderRequest(request_id="m", viewport_id="t", series_uid=pet.series_instance_uid,
                                    viewports=(("mip", "m"),))
    suv = renderer.render(request).frames[0]
    source = renderer.render(replace(request, value_unit="source")).frames[0]
    peak = lambda f: f.peak_positions[np.unravel_index(np.nanargmax(f.modality_pixel), f.modality_pixel.shape)]
    np.testing.assert_allclose(peak(suv), [4, -2, 2])
    np.testing.assert_allclose(peak(source), [4, -4, 2])


def test_fusion_roi_stats_recomputed_after_registration(qt_app, paired_series):
    catalog, ct, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    renderer = PetReconstructor(catalog, VolumeManager())
    workspace.renderRequested.connect(lambda r: workspace.handleRenderResult(renderer.render(r)))
    workspace.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    tab = next(iter(workspace._tab_dict.values()))
    viewport = tab.activeViewport
    tab.toolController.selectInteraction("measure:rect")
    viewport.beginInteraction(0, 0, 1, True, 1.7, .1, .01, .01)
    viewport.endInteraction(20, 20, True, 2.3, 1.4)
    item = viewport.measurementController.measurementItems[0]
    assert item["metrics"]["mean"] == pytest.approx(4.)
    assert item["secondaryMetrics"]["mean"] == pytest.approx(2000.)
    viewport.setPetUnit("kbqml")
    converted = viewport.measurementController.measurementItems[0]
    assert converted["metrics"]["mean"] == pytest.approx(2.)
    assert converted["secondaryMetrics"] == item["secondaryMetrics"]
    tab.setRegistrationParameter(0, 2.)
    moved = viewport.measurementController.measurementItems[0]
    assert moved["metrics"]["mean"] == 0
    assert moved["secondaryMetrics"] == item["secondaryMetrics"]
    mip = next(v for v in tab.viewports_by_id.values() if v.viewportRole == "mip")
    assert mip._measurement_context(0, 0) is None
    tab.activateViewport(mip.viewportId)
    prompts = []
    tab.toolController.fullResetConfirmationRequested.connect(lambda scope, losses: prompts.append((scope, losses)))
    tab.toolController.activateTool("reset")
    assert prompts == [("reset.petLayout", ["reset.measurements"])]
    assert viewport.measurementController.measurementItems
    tab.toolController.confirmFullReset()
    assert not viewport.measurementController.measurementItems
    workspace.shutdown()


def test_stale_batches_failure_rollback_and_registration_files(qt_app, paired_series, tmp_path):
    catalog, ct, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    requests = []
    workspace.renderRequested.connect(requests.append)
    workspace.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    tab = next(iter(workspace._tab_dict.values()))
    renderer = PetReconstructor(catalog, VolumeManager())
    first = renderer.render(requests[-1])
    tab.handleRenderResult(first)
    tab.petController.setPetUnit("kbqml")
    stale = renderer.render(requests[-1])
    tab.petController.setPetUnit("source")
    tab.handleRenderResult(stale)
    tab.handleRenderFailure(RenderFailure(request_id=stale.response_id, viewport_id=stale.viewport_id, error=ValueError("old")))
    assert tab.petController.petUnitPending
    assert tab.petController.petActiveUnitId == "suvbw"
    tab.handleRenderFailure(RenderFailure(request_id=requests[-1].request_id, viewport_id=first.viewport_id, error=ValueError("new")))
    assert not tab.petController.petUnitPending
    assert tab.petController.petActiveUnitId == "suvbw"
    tab.setRegistrationActive(True)
    tab.setRegistrationParameter(3, 30)
    tab.finishRegistrationPreview()
    tab.handleRenderResult(renderer.render(requests[-1]))
    matrix, pivot = tab.matrix.copy(), tab.pivot.copy()
    path = tmp_path / "registration.json"
    tab.save_registration_to(path)
    source = ct.instances[0].path
    original = source.read_bytes()
    tab.save_registration_to(source)
    assert source.read_bytes() == original and tab._error
    tab.resetRegistration()
    tab.load_registration_from(path)
    np.testing.assert_array_equal(tab.matrix, matrix)
    np.testing.assert_array_equal(tab.pivot, pivot)
    tab.setRegistrationParameter(0, 100)
    tab.handleRenderFailure(RenderFailure(request_id=requests[-1].request_id, viewport_id=first.viewport_id, error=ValueError("failed")))
    np.testing.assert_array_equal(tab.matrix, matrix)
    workspace.shutdown()


def test_context_fusion_never_reuses_a_previous_pair(qt_app, paired_series):
    from voxplane.ui.controller.panel_controller import PanelController

    catalog, ct, pet = paired_series
    panel = PanelController(series_catalog=catalog)
    other = replace(ct, series_instance_uid=generate_uid(), patient_id="another")
    panel._scan_series_record = {r.series_instance_uid: r for r in (ct, pet, other)}
    opened = []
    panel.fusionCreateRequested.connect(lambda *args: opened.append(args))
    panel.selectSeries(ct.series_instance_uid)
    panel.selectSeriesWithModifiers(pet.series_instance_uid, True)
    panel.requestFusionView(other.series_instance_uid)
    assert not opened and panel.fusionDialogOpen
    assert panel.fusionAnchor["seriesUid"] == other.series_instance_uid and not panel.fusionCanConfirm
    panel.cancelFusion()
    # A menu whose target disappeared must not fall back to the current selection.
    panel.requestFusionView("missing")
    assert not opened and not panel.fusionDialogOpen
    panel.requestFusionView(pet.series_instance_uid)
    assert opened == [(ct.series_instance_uid, pet.series_instance_uid)]
    panel.shutdown()


def test_selection_flows_and_identity_confirmation(qt_app, paired_series):
    from voxplane.ui.controller.panel_controller import PanelController
    catalog, ct, pet = paired_series
    panel = PanelController(series_catalog=catalog)
    panel._scan_series_record = {r.series_instance_uid: r for r in (ct, pet)}
    opened = []
    panel.fusionCreateRequested.connect(lambda *args: opened.append(args))
    panel.selectSeries(pet.series_instance_uid)
    panel.selectSeriesWithModifiers(ct.series_instance_uid, True)
    panel.selectContextSeries(pet.series_instance_uid)
    assert len(panel.selectedSeriesUids) == 2
    panel.requestFusionView()
    assert opened == [(ct.series_instance_uid, pet.series_instance_uid)]
    assert not panel.fusionDialogOpen
    panel.selectSeries(ct.series_instance_uid)
    panel.requestFusionView()
    assert panel.fusionDialogOpen
    assert panel.fusionCandidates[0]["seriesUid"] == pet.series_instance_uid
    panel.cancelFusion()
    assert len(opened) == 1
    panel._scan_series_record[pet.series_instance_uid] = replace(pet, patient_id="")
    panel.requestFusionView()
    assert not panel.fusionCandidates
    panel.setFusionShowAllPatients(True)
    panel.selectFusionPartner(pet.series_instance_uid)
    panel.confirmFusion(False)
    assert panel.fusionDialogOpen and panel.fusionIdentityWarning
    assert len(opened) == 1
    panel.confirmFusion(True)
    assert len(opened) == 2
    panel._scan_series_record[pet.series_instance_uid] = replace(pet, study_instance_uid="2.25.72")
    panel.requestFusionView()
    assert not panel.fusionCandidates
    panel.setFusionShowAllPatients(True)
    panel.selectFusionPartner(pet.series_instance_uid)
    panel.confirmFusion(False)
    assert "不同检查" in panel.fusionIdentityWarning and "签发机构" in panel.fusionIdentityWarning
    assert len(opened) == 2
    panel.requestFusionView()
    panel.selectFusionPartner(ct.series_instance_uid)
    assert "一个 CT" in panel.fusionError
    assert not panel.fusionCanConfirm
    panel.confirmFusion(True)
    assert len(opened) == 2
    panel.selectFusionPartner(pet.series_instance_uid)
    panel.removeSeries(pet.series_instance_uid)
    panel.confirmFusion(True)
    assert panel.fusionError
    panel.shutdown()


def test_pair_candidates_only_offer_complementary_patient_series(qt_app, paired_series):
    from voxplane.ui.controller.panel_controller import PanelController
    catalog, ct, pet = paired_series
    ct, pet = (replace(s, patient_id_issuer="DEMO-SITE") for s in (ct, pet))
    other = replace(ct, series_instance_uid="unrelated", patient_id="other-patient")
    old = replace(ct, series_instance_uid="prior", study_instance_uid="2.25.83")
    invalid = replace(ct, series_instance_uid="localizer", instances=ct.instances[:1])
    panel = PanelController(series_catalog=catalog)
    panel._scan_series_record = {r.series_instance_uid: r for r in (other, old, ct, invalid, pet)}
    panel.selectSeries(pet.series_instance_uid)
    panel.requestFusionView()
    assert panel.fusionTargetModality == "CT"
    assert panel.fusionAnchor["seriesUid"] == pet.series_instance_uid
    assert {r["seriesUid"] for r in panel.fusionCandidates} == {ct.series_instance_uid, "prior", "localizer"}
    assert panel.fusionPartnerUid == ct.series_instance_uid
    assert panel.fusionCanConfirm
    panel.selectFusionPartner("localizer")
    assert not panel.fusionCanConfirm
    panel.setFusionShowAllPatients(True)
    panel.selectFusionPartner("unrelated")
    assert panel.fusionIdentityWarning
    panel.setFusionShowAllPatients(False)
    assert not panel.fusionPartnerUid
    assert not panel.fusionCanConfirm
    panel.selectSeries(ct.series_instance_uid)
    panel.requestFusionView()
    assert panel.fusionTargetModality == "PET"
    assert [r["seriesUid"] for r in panel.fusionCandidates] == [pet.series_instance_uid]
    panel.shutdown()


@pytest.mark.parametrize("role", ["pet", "fusion", "mip"])
def test_pet_range_drag_cannot_cross_a_linked_unit_change(qt_app, paired_series, role):
    catalog, ct, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    renderer = PetReconstructor(catalog, VolumeManager())
    requests = []
    workspace.renderRequested.connect(requests.append)
    try:
        workspace.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        tab = workspace.activeTab
        tab.handleRenderResult(renderer.render(requests[-1]))
        tab.toolController.activateTool("pet-window")
        view = next(v for v in tab.viewports_by_id.values() if v.viewportRole == role)

        def press():
            view.beginInteraction(20., 20., 1, True, .1, .1, .01, .01)

        press()
        assert view.hasActiveDrag()
        tab.petController.setPetUnit("kbqml")
        assert view.petUnitPending and not view.hasActiveDrag()
        press()
        assert not view.hasActiveDrag()
        # The independent CT range can still be adjusted during PET loading.
        tab.toolController.activateTool("ct-window")
        ct_view = next(v for v in tab.viewports_by_id.values() if v.viewportRole == "ct")
        ct_view.beginInteraction(20., 20., 1, True, .1, .1, .01, .01)
        assert ct_view.hasActiveDrag()
        tab.handleRenderResult(renderer.render(requests[-1]))
        assert not view.petUnitPending and view.petActiveUnitId == "kbqml"
        assert view.petDisplayUpper == pytest.approx(2.5)
        tab.toolController.activateTool("pet-window")
        press()
        assert view.hasActiveDrag()
    finally:
        workspace.shutdown()


def test_registration_tool_and_window_are_independent(qt_app, paired_series):
    from voxplane.model import ToolType, PointerPosition, ImagePoint, Point
    from voxplane.utils.utils import _display_number
    catalog, ct, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    renderer = PetReconstructor(catalog, VolumeManager())
    workspace.renderRequested.connect(lambda r: workspace.handleRenderResult(renderer.render(r)))
    workspace.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    tab = next(iter(workspace._tab_dict.values()))
    fusion = next(v for v in tab.viewports_by_id.values() if v.viewportRole == "fusion")
    ct_view = next(v for v in tab.viewports_by_id.values() if v.viewportRole == "ct")
    mip = next(v for v in tab.viewports_by_id.values() if v.viewportRole == "mip")
    assert tab.petColorMap == "grayscale-inverted"
    assert mip.canvasBackgroundColor == "#ffffff"
    assert fusion.canvasBackgroundColor != "#ffffff"
    assert fusion.crosshairStyle["armLength"] == mip.crosshairStyle["armLength"] == 8
    center = fusion._crosshair_image_position
    distant_line = PointerPosition(Point(0, 0), ImagePoint(center.column + 100, center.row))
    assert fusion._crosshair_hit_test(distant_line, 1, 1) is None
    tab.setCompactCrosshair(False)
    assert fusion._crosshair_hit_test(distant_line, 1, 1) is not None
    # This fixture has 2 mm pixels. Pixel tolerances must be converted exactly
    # once, including through the PET override of the shared MPR hit test.
    assert fusion._plane_geometry.row_spacing == fusion._plane_geometry.column_spacing == 2
    nearby = PointerPosition(Point(0, 0), ImagePoint(center.column + 2, center.row + 2))
    outside = PointerPosition(Point(0, 0), ImagePoint(center.column + 3, center.row + 3))
    assert fusion._crosshair_hit_test(nearby, 4, 1).value == 'center'
    assert fusion._crosshair_hit_test(outside, 4, 1) is None
    tab.setCompactCrosshair(True)
    assert fusion._crosshair_hit_test(outside, 4, 1).value == 'center'
    tab.toolController.activateTool("registration")
    assert tab.registrationActive
    assert tab.toolController.activePanel == "registration"
    tab.setRegistrationParameter(0, 1)
    transform = tab.matrix.copy()
    tab.toolController.activateTool("ct-window")
    assert not tab.registrationActive
    assert tab.toolController.activePanel == "ct-window"
    tab.setCtWindow(1999.72, 1589.13)
    np.testing.assert_array_equal(tab.matrix, transform)
    assert ct_view.overlayInfo["windowCenter"] == "1999.72"
    assert ct_view.overlayInfo["windowWidth"] == "1589.13"
    assert fusion.overlayInfo["ctWindowCenter"] == "1999.72"
    assert fusion.overlayInfo["ctWindowWidth"] == "1589.13"
    assert _display_number(29.9, 0) == "30"
    pet_window = tab.pet_display.target
    ct_view.applyColorMap("cardiac")
    assert ct_view.activeColorMap == "grayscale"
    assert tab.petColorMap == "grayscale-inverted"
    tab.setPetColorMap("cardiac")
    tab.setFusionColorMap("hotMetal")
    tab.setOpacity(.75)
    tab.toolController.activateTool("pseudocolor")
    tab.toolController.resetActiveTool()
    assert tab.petColorMap == "grayscale-inverted" and tab.fusionColorMap == "hotIron"
    assert tab.opacity == .75 and tab.pet_display.target == pet_window
    assert tab.ctCenter == 1999.72
    np.testing.assert_array_equal(tab.matrix, transform)
    tab.toolController.activateTool("fusion-blend")
    tab.toolController.resetActiveTool()
    assert tab.opacity == .5 and tab.pet_display.target == pet_window
    np.testing.assert_array_equal(tab.matrix, transform)
    assert [item["toolType"] for item in tab.toolController.tools][:5] == [
        "ct-window", "pet-window", "scroll", "pan", "zoom"]
    tab.toolController.activateTool("registration")
    tab.toolController.resetActiveTool()
    np.testing.assert_array_equal(tab.matrix, np.eye(4))
    assert tab.pet_display.target == pet_window
    assert tab.ctCenter == 1999.72
    tab.toolController.activateTool("pan")
    assert not tab.registrationActive
    assert ToolType.REGISTRATION.value in {t["toolType"] for t in tab.toolController.tools}
    tab.setCompactCrosshair(False)
    assert "armLength" not in fusion.crosshairStyle
    workspace.shutdown()


@pytest.mark.parametrize("missing_weight", [False, True])
def test_pet_volume_window_accounts_for_later_slice_uptake(paired_series, missing_weight):
    _, _, pet = paired_series
    for instance, upper in zip(pet.instances, (1000., 14000., 3000.)):
        ds = pydicom.dcmread(instance.path)
        ds.WindowCenter = upper / 2
        ds.WindowWidth = upper
        if missing_weight and upper == 14000:
            del ds.PatientWeight
        ds.save_as(instance.path, enforce_file_format=True)
    volume = VolumeManager().get_or_build(pet)
    scale = volume.pixel_value_meta.scale_from_source
    assert volume.default_window.width == pytest.approx(14000 * scale)


def test_irregular_pet_uses_true_ipp_for_mpr_fusion_and_native_stack(paired_series):
    from voxplane.core.pet_fusion import fusion_series_error
    from voxplane.model import StackRenderRequest
    from voxplane.model.render_models import VolumeLoadRequest
    from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker

    catalog, ct, pet = paired_series
    middle = pet.instances[1]
    ds = pydicom.dcmread(middle.path)
    ds.ImagePositionPatient = [0, 0, 1.94]
    _write_dataset(ds, middle.path)
    pet = _build_series_record([_read_instance(i.path) for i in pet.instances])
    catalog.update(DicomFolderScanSnapshot(pet.first_file.parent, 6, 6, 0, [ct, pet]))
    assert not fusion_series_error(pet)
    with pytest.raises(ValueError):
        VolumeManager.validate_reconstruction_grid(pet)  # Source-referenced SEG requires native geometry.
    manager = VolumeManager()
    expected_bqml = 2000 + 1000 * (.06 / 2.06)
    vol = manager.get_or_build(pet)
    assert vol.geometry.slice_spacing == pytest.approx(2.)
    assert vol.source_pixels[1, 1, 2] == pytest.approx(expected_bqml)
    assert vol.suv_pixels[1, 1, 2] == pytest.approx(.002 * expected_bqml)

    worker = DicomRenderWorker(catalog, manager)
    results, failures = [], []
    worker.render_finished.connect(results.append)
    worker.render_failed.connect(failures.append)
    worker.handleRenderRequest(StackRenderRequest(request_id='stack', viewport_id='a',
        series_uid=pet.series_instance_uid, slice_index=1, window=None, inverted=False))
    assert results[-1].modality_pixel[1, 2] == pytest.approx(4.)
    assert results[-1].frame_meta.geometry.image_position_patient == pytest.approx((0, 0, 1.94))
    worker.handleRenderRequest(VolumeLoadRequest(request_id='3d', viewport_id='a', series_uid=pet.series_instance_uid))
    assert results[-1].volume.modality_pixels[1, 1, 2] == pytest.approx(.002 * expected_bqml)
    for ct_uid, roles in ((None, ('axial', 'coronal', 'sagittal', 'mip')),
                          (ct.series_instance_uid, ('ct', 'pet', 'fusion', 'mip'))):
        worker.handleRenderRequest(PetBatchRenderRequest(request_id='mpr', viewport_id='a',
            series_uid=pet.series_instance_uid, ct_series_uid=ct_uid, viewports=tuple((r, r) for r in roles)))
        assert not failures
        assert len(results[-1].frames) == 4
        axial = results[-1].frames[0 if ct_uid is None else 1]
        assert np.nanmax(axial.modality_pixel) == pytest.approx(.002 * expected_bqml)
