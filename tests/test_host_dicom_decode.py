"""Exercise shared quantitative pixels through VoxPlane's render entry points."""

from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pydicom
import pytest
from pydicom.dataset import Dataset
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkRenderingOpenGL2 import vtkGenericOpenGLRenderWindow
from vtkmodules.vtkRenderingUI import vtkGenericRenderWindowInteractor

from test_color_dicom import scan_color
from test_dicom_tags import wait_until
from test_measurement_qml import qt_app
from test_pet_fusion import paired_series
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import DicomFolderScanSnapshot, MontageRenderRequest, MprPlane, StackRenderRequest, WindowLevel
from voxplane.model.render_models import MprRenderRequest, VolumeLoadRequest
from voxplane.ui.app_controller import AppController
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.standalone_pet_volume_backend import StandalonePetVolumeBackend
from voxplane.ui.volume_render_backend import VolumeRenderBackend
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker


def _render(worker, series, request_type, **kwargs):
    results, failures = [], []
    worker.render_finished.connect(results.append)
    worker.render_failed.connect(failures.append)
    try:
        worker.handleRenderRequest(request_type(request_id="test", viewport_id="v",
                                                series_uid=series.series_instance_uid, **kwargs))
    finally:
        worker.render_finished.disconnect(results.append)
        worker.render_failed.disconnect(failures.append)
    assert not failures, failures
    return results[0]


def test_ct_3d_uses_stored_padding_even_when_hu_collide(paired_series):
    catalog, ct, _ = paired_series
    for instance in ct.instances:
        ds = pydicom.dcmread(instance.path)
        # Padding and anatomy map to the same float32 HU. Only stored zero is padding.
        ds.add_new((0x0028, 0x0120), "US", 0)
        ds.RescaleSlope, ds.RescaleIntercept = 1e-8, -1000
        pixels = np.ones((4, 4), dtype=np.uint16)
        pixels[0, 0] = 0
        ds.PixelData = pixels.tobytes()
        ds.save_as(instance.path, enforce_file_format=True)
    worker = DicomRenderWorker(catalog, VolumeManager())
    stack = _render(worker, ct, StackRenderRequest, slice_index=0, window=None, inverted=False)
    mpr = _render(worker, ct, MprRenderRequest, plane=MprPlane.AXIAL, mpr_frame=None,
                  window=None, inverted=False)
    volume = _render(worker, ct, VolumeLoadRequest).volume
    np.testing.assert_array_equal(stack.modality_pixel, volume.modality_pixels[0])
    assert np.isnan(volume.modality_pixels[:, 0, 0]).all()
    assert np.all(volume.modality_pixels[:, 0, 1] == -1000)
    assert np.isnan(mpr.modality_pixel).sum() == 1
    assert np.all(mpr.modality_pixel[np.isfinite(mpr.modality_pixel)] == -1000)

    window = vtkGenericOpenGLRenderWindow()
    interactor = vtkGenericRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    backend = VolumeRenderBackend(Mock(GetRenderWindow=lambda: window))
    try:
        prepare, args = backend.preparation_request(volume)
        backend.set_volume(volume, prepare(*args))
        mask = backend.mapper.GetMaskInput().GetPointData().GetScalars()
        np.testing.assert_array_equal(vtk_to_numpy(mask), np.isfinite(volume.modality_pixels).ravel() * 255)
        scalars = vtk_to_numpy(backend.mapper.GetInput().GetPointData().GetScalars())
        assert np.isfinite(scalars).all()
        assert np.all(scalars[vtk_to_numpy(mask) != 0] == -1000)
    finally:
        backend.dispose()


def test_standalone_pet_3d_preserves_missing_voxels_and_per_slice_calibration(paired_series):
    catalog, _, pet = paired_series
    for z, instance in enumerate(pet.instances):
        ds = pydicom.dcmread(instance.path)
        ds.add_new((0x0028, 0x0120), "US", 65535)
        ds.RescaleSlope, ds.RescaleIntercept = 0.5 + z, 0
        ds.PatientWeight = 70 * (z + 1)
        pixels = ds.pixel_array.copy()
        pixels[0, 0] = 65535
        ds.PixelData = pixels.tobytes()
        ds.save_as(instance.path, enforce_file_format=True)
    worker = DicomRenderWorker(catalog, VolumeManager())
    suv = _render(worker, pet, VolumeLoadRequest).volume
    activity = _render(worker, pet, VolumeLoadRequest, value_unit="kbqml").volume
    np.testing.assert_allclose(suv.modality_pixels[:, 1, 2], [1, 12, 45], rtol=1e-6)
    np.testing.assert_allclose(activity.modality_pixels[:, 1, 2], [.5, 3, 7.5], rtol=1e-6)
    assert np.isnan(suv.modality_pixels[:, 0, 0]).all()
    assert np.isnan(activity.modality_pixels[:, 0, 0]).all()
    assert np.all(suv.modality_pixels[:, 0, 1] == 0)

    window = vtkGenericOpenGLRenderWindow()
    interactor = vtkGenericRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    backend = StandalonePetVolumeBackend(Mock(GetRenderWindow=lambda: window), Mock())
    try:
        prepare, args = backend.preparation_request(suv)
        prepared = prepare(*args)
        np.testing.assert_array_equal(prepared.validity, np.isfinite(suv.modality_pixels))
        assert np.all(prepared.pixels[:, 0, 0] == 0)
        assert np.all(prepared.mask_pixels[:, 0, 0] == 0)
        assert np.all(prepared.mask_pixels[:, 0, 1] == 255)
        backend.set_volume(suv, prepared)
        mask = backend.mapper.GetMaskInput().GetPointData().GetScalars()
        scalars = backend.mapper.GetInput().GetPointData().GetScalars()
        np.testing.assert_array_equal(vtk_to_numpy(mask), np.isfinite(suv.modality_pixels).ravel() * 255)
        np.testing.assert_array_equal(vtk_to_numpy(scalars), np.nan_to_num(suv.modality_pixels).ravel())
    finally:
        backend.dispose()


def test_pet_montage_uses_current_series_decay_reference(paired_series):
    catalog, _, pet = paired_series
    worker = DicomRenderWorker(catalog, VolumeManager())
    options = dict(slice_index=1, window=None, inverted=False)
    stack = _render(worker, pet, StackRenderRequest, **options)
    montage = _render(worker, pet, MontageRenderRequest, **options)
    np.testing.assert_array_equal(stack.modality_pixel, montage.modality_pixel)
    assert stack.frame_meta.pixel_value_meta == montage.frame_meta.pixel_value_meta
    assert montage.modality_pixel[1, 2] == pytest.approx(4)

    # A refreshed series can invalidate the common reference without changing this file.
    pet = replace(pet, pet_series_start="")
    catalog.update(DicomFolderScanSnapshot(pet.first_file.parent, 3, 3, 0, [pet]))
    downgraded = _render(worker, pet, MontageRenderRequest, **options)
    assert downgraded.frame_meta.pixel_value_meta.unit == "Bq/ml"
    assert downgraded.modality_pixel[1, 2] == 2000


def test_pet_montage_keeps_subunit_window(paired_series):
    catalog, _, pet = paired_series
    worker = DicomRenderWorker(catalog, VolumeManager())
    options = dict(slice_index=0, window=WindowLevel(.25, .5), inverted=False)
    stack = _render(worker, pet, StackRenderRequest, **options)
    montage = _render(worker, pet, MontageRenderRequest, **options)
    assert montage.frame_meta.window == stack.frame_meta.window == options["window"]
    np.testing.assert_array_equal(montage.image, stack.image)


def test_montage_source_fallback_uses_its_own_window(qt_app, paired_series):
    catalog, _, pet = paired_series
    instance = pet.instances[1]
    ds = pydicom.dcmread(instance.path)
    del ds.PatientWeight
    ds.WindowCenter, ds.WindowWidth = 2000, 4000
    ds.save_as(instance.path, enforce_file_format=True)

    provider = DicomImageProvider()
    workspace = WorkspaceController(catalog, provider)
    worker = DicomRenderWorker(catalog, VolumeManager())
    pending = []
    workspace.renderRequested.connect(pending.append)
    worker.render_finished.connect(workspace.handleRenderResult)
    try:
        workspace.createTab(pet.series_instance_uid, "PET", "montage")
        view = workspace.activeViewport
        view.setVisibleRange(0, 2)
        while pending:
            worker.handleRenderRequest(pending.pop(0))
        assert view._display_frames[0].pixel_value_meta.unit == "SUVbw"
        assert view._display_frames[1].pixel_value_meta.unit == "Bq/ml"
        assert view._display_frames[1].window == WindowLevel(2000, 4000)
        assert provider._images[view.image_key(1)].pixelColor(2, 1).red() == 127
    finally:
        workspace.shutdown()


def _set_pet_rwvm(pet, slope, intercept):
    for instance in pet.instances:
        ds = pydicom.dcmread(instance.path)
        ds.Units = "CNTS"
        del ds.PatientWeight
        ds.WindowCenter, ds.WindowWidth = 2000, 4000
        code = Dataset()
        code.CodingSchemeDesignator, code.CodeValue, code.CodeMeaning = "UCUM", "Bq/ml", "Bq/ml"
        item = Dataset()
        item.MeasurementUnitsCodeSequence = [code]
        item.add_new((0x0040, 0x9216), "US", 0)
        item.add_new((0x0040, 0x9211), "US", 4000)
        item.RealWorldValueSlope, item.RealWorldValueIntercept = slope, intercept
        ds.RealWorldValueMappingSequence = [item]
        ds.save_as(instance.path, enforce_file_format=True)


@pytest.fixture
def pet_workspace(qt_app, paired_series):
    catalog, _, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    worker = DicomRenderWorker(catalog, VolumeManager())
    workspace.renderRequested.connect(worker.handleRenderRequest)
    worker.render_finished.connect(workspace.handleRenderResult)
    try:
        yield workspace, pet
    finally:
        workspace.shutdown()


@pytest.mark.parametrize("mode", ["2d", "mpr", "3d"])
def test_reversing_pet_calibration_uses_destination_unit_window(pet_workspace, mode):
    workspace, pet = pet_workspace
    _set_pet_rwvm(pet, -2., 10_000.)
    workspace.createTab(pet.series_instance_uid, "PET", mode)
    view = workspace.activeViewport
    if mode == "3d":
        assert view.petUnit == "kBq/ml"
        assert view.petUpper == pytest.approx(10)
        view.setPetUpper(8)
        view.setPetThreshold(2)
        view.setPetUnit("source")
        assert view.petUnit == "counts"
        assert view.petUpper == pytest.approx(4000)
        assert view.petThreshold == pytest.approx(400)
    else:
        display = workspace.activeTab.pet_display if mode == "mpr" else view._pet_display
        assert display.applied.meta.unit == "kBq/ml"
        display.set_upper(8)
        display.set_unit("source")
        assert display.applied.meta.unit == "counts"
        assert display.applied.meta.quantification == "native"
        assert display.applied.upper == pytest.approx(4000)
    assert np.nanmax(view.volume.modality_pixels if mode == "3d" else view._modality_pixel) > 0


def test_pet_stack_uses_calibration_of_newly_available_unit(pet_workspace):
    workspace, pet = pet_workspace
    ds = pydicom.dcmread(pet.instances[0].path)
    del ds.PatientWeight
    ds.WindowCenter, ds.WindowWidth = 1000, 2000
    ds.save_as(pet.instances[0].path, enforce_file_format=True)

    workspace.createTab(pet.series_instance_uid, "PET", "2d")
    view = workspace.activeViewport
    display = view._pet_display
    assert display.applied.meta.unit == "Bq/ml"
    assert not any(o.available for o in display.applied.meta.unit_options if o.unit_id == "suvbw")
    view.setSliceIndex(1)
    assert display.applied.meta.unit == "Bq/ml"
    view.setPetUnit("suvbw")
    assert display.applied.meta.unit == "SUVbw"
    assert display.applied.upper == pytest.approx(4)
    assert view._modality_pixel[1, 2] == pytest.approx(4)


def test_mpr_reference_restores_pet_window_and_threshold_with_rwvm_offset(pet_workspace):
    workspace, pet = pet_workspace
    _set_pet_rwvm(pet, 2., 1000.)
    workspace.createTab(pet.series_instance_uid, "PET", "mpr")
    tab = workspace.activeTab
    layout = tab._mpr_layout
    layout._set_layout("quad")
    view = layout._view
    assert view.petUnit == "kBq/ml"
    view.setPetUpper(4.)
    view.setPetThreshold(2.)
    stored = layout.snapshot()

    tab.pet_display.set_unit("source")
    assert view.petUnit == "counts"
    layout.restore(stored)
    assert view.petUpper == pytest.approx(1500)
    assert view.petThreshold == pytest.approx(500)
    assert stored["pet"]["offset"] == pytest.approx(1)

    # A workspace saved before affine offsets still describes its old scale-only range.
    del stored["pet"]["offset"]
    layout.restore(stored)
    assert view.petUpper == pytest.approx(2000)
    assert view.petThreshold == pytest.approx(1000)


def test_pet_workspace_preserves_saved_source_ranges_after_reverse_unit_conversion(qt_app, tmp_path, paired_series):
    _, _, pet = paired_series
    _set_pet_rwvm(pet, -2., 10_000.)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        snapshot = list(DicomFolderScanner().scan(tmp_path))[-1]
        app.panelController.update_series_session(snapshot)
        app.panelController._update_series_record(snapshot)
        workspace = app.workspaceController
        workspace.createTab(pet.series_instance_uid, "PET", "mpr")
        tab = workspace.activeTab
        wait_until(lambda: tab.ready)
        tab.mprLayout._set_layout("quad")
        tab.pet_display.set_unit("source")
        wait_until(lambda: tab.pet_display.applied.meta.unit == "counts")
        tab.pet_display.set_upper(1800)
        reference = tab.mprLayout.volumeViewport
        reference.setPetUpper(1600)
        reference.setPetThreshold(400)

        path = tmp_path / "reversed-pet.voxworkspace"
        manager = app.workspaceDocumentController
        assert manager.save_to(path)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        assert manager.restore_from(path)
        wait_until(lambda: not manager.busy, timeout=20000)
        assert not manager.isError, manager.message
        restored = workspace.activeTab
        assert restored.pet_display.applied.meta.unit == "counts"
        assert restored.pet_display.applied.upper == pytest.approx(1800)
        reference = restored.mprLayout.volumeViewport
        assert reference.petUpper == pytest.approx(1600)
        assert reference.petThreshold == pytest.approx(400)
    finally:
        app.shutdown()


def test_color_montage_matches_stack_pixels_and_ignores_scalar_display_settings(tmp_path):
    _, _, snapshot = scan_color(tmp_path, frames=2)
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    worker = DicomRenderWorker(catalog, VolumeManager())
    series = snapshot.series[0]
    options = dict(slice_index=1, window=WindowLevel(100, 8), inverted=True, color_map="hot-iron")
    stack = _render(worker, series, StackRenderRequest, **options)
    montage = _render(worker, series, MontageRenderRequest, **options)
    np.testing.assert_array_equal(montage.image, stack.image)
    assert montage.frame_meta.window == stack.frame_meta.window == WindowLevel(127.5, 255)
    assert not montage.frame_meta.inverted and not stack.frame_meta.inverted
    assert montage.modality_pixel is stack.modality_pixel is None
