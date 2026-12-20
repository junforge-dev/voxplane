from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest
from vtkmodules.vtkRenderingOpenGL2 import vtkGenericOpenGLRenderWindow
from vtkmodules.vtkRenderingUI import vtkGenericRenderWindowInteractor
from vtkmodules.util.numpy_support import vtk_to_numpy

from test_pet_fusion import paired_series
from test_measurement_qml import qt_app
from voxplane.core.pet_reconstruction import PetReconstructor
from voxplane.core.volume_manager import VolumeManager
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.pet_volume_render_backend import (
    PetVolumeRenderBackend, fusion_camera_geometry, padding_safe_vtk, pet_transfer_functions,
)


@pytest.fixture
def fusion_scene(qt_app, paired_series):
    catalog, ct, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    requests = []
    workspace.renderRequested.connect(requests.append)
    workspace.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    source = workspace.activeTab
    renderer = PetReconstructor(catalog, VolumeManager())
    source.handleRenderResult(renderer.render(requests[-1]))
    yield workspace, source, renderer, requests
    workspace.shutdown()


def test_volume_tab_uses_committed_volumes_and_survives_source_close(fusion_scene, monkeypatch):
    workspace, source, renderer, requests = fusion_scene
    initial_requests = len(requests)
    source.openVolumeView()
    view, tab_id = workspace.activeViewport, workspace.activeTabId
    assert view.isFusionVolume and view.scene is source._last_result
    assert len(requests) == initial_requests  # no duplicate load / 2D render
    assert view.loadState == "ready" and len(workspace.currentTabAllViewports) == 1
    assert len(source.viewports_by_id) == 4
    assert {item["toolType"] for item in workspace.activeTab.toolController.tools} == {
        "window", "pan", "zoom", "volume-rotate", "volume-direction", "volume-preset", "reset"}
    view.setVolumeMode("pet")
    view.setPetOpacity(.4)
    source.openVolumeView()
    assert workspace.activeViewport is view and view.volumeMode == "pet"
    initial = view.scene
    source.setRegistrationActive(True)
    source.begin_registration_drag()
    transform = source.matrix.copy()
    transform[0, 3] = 2
    source.set_registration(transform, preview=True)
    source.handleRenderResult(renderer.render(requests[-1]))
    assert view.scene is initial  # partial interactive MIP is not a 3D snapshot
    source.finishRegistrationPreview()
    source.handleRenderResult(renderer.render(requests[-1]))
    assert view.scene is source._last_result and view.scene.request.transform[3] == 2
    source.petController.setPetUnit("kbqml")
    source.handleRenderResult(renderer.render(requests[-1]))
    assert view.petUnit == "kBq/ml"
    assert view.petThreshold == pytest.approx(view.petUpper*.1)
    from PySide6.QtWidgets import QMessageBox
    with monkeypatch.context() as closing:
        closing.setattr(QMessageBox, 'exec', lambda self: QMessageBox.Close)
        workspace.closeTab(source._tab_config.tab_id)
    assert view.source_workspace is None and "快照" in view.sceneLabel
    snapshot = view.scene
    source.snapshotCommitted.emit(initial)
    assert view.scene is snapshot
    workspace.closeTab(tab_id)
    assert view.scene is None and view.volume is None


def test_multivolume_preserves_grids_transform_and_transfer_functions(fusion_scene):
    workspace, source, _, _ = fusion_scene
    source.openVolumeView()
    view = workspace.activeViewport
    window = vtkGenericOpenGLRenderWindow()
    interactor = vtkGenericRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    widget = Mock()
    widget.GetRenderWindow.return_value = window
    widget.width.return_value, widget.height.return_value = 640, 480
    backend = PetVolumeRenderBackend(widget, view)
    try:
        backend.set_volume(view.volume)
        backend.apply_display(view.display_state)
        ct_image, pet_image = [backend.mapper.GetInputDataObject(port, 0) for port in (0, 1)]
        for image, volume in ((ct_image, view.scene.ct_volume), (pet_image, view.scene.pet_volume)):
            np.testing.assert_allclose(image.GetOrigin(), volume.geometry.origin_patient)
            np.testing.assert_array_equal(vtk_to_numpy(image.GetPointData().GetScalars()),
                                         volume.modality_pixels.ravel())
        transform = np.eye(4)
        transform[:3, :3] = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]
        transform[:3, 3] = [9, 4, 0]
        view.accept_snapshot(replace(view.scene, request=replace(view.scene.request,
                                                               transform=tuple(transform.ravel()))))
        backend.apply_display(view.display_state)
        matrix = backend.layers[1].GetUserMatrix()
        np.testing.assert_allclose([[matrix.GetElement(r, c) for c in range(4)] for r in range(4)], transform)
        assert backend.mapper.GetInputDataObject(0, 0) is ct_image
        assert backend.mapper.GetInputDataObject(1, 0) is pet_image
        for mode in ("ct", "pet", "fusion"):
            view.setVolumeMode(mode)
            backend.apply_display(view.display_state)
            ct_alpha = backend.layers[0].GetProperty().GetScalarOpacity().GetValue(2000)
            pet_alpha = backend.layers[1].GetProperty().GetScalarOpacity().GetValue(view.petUpper)
            assert (ct_alpha > 0) == (mode != "pet")
            assert (pet_alpha > 0) == (mode != "ct")
        assert backend.mapper.GetBlendMode() == 0  # same-ray compositing
    finally:
        backend.dispose()


def test_padding_and_camera_fit_do_not_modify_quantitative_data(fusion_scene):
    _, source, _, _ = fusion_scene
    ct, pet = source._last_result.ct_volume, source._last_result.pet_volume
    pixels = pet.modality_pixels.copy()
    pixels[0, 0, 0] = np.nan
    image, _ = padding_safe_vtk(replace(pet, modality_pixels=pixels), pet=True)
    assert vtk_to_numpy(image.GetPointData().GetScalars())[0] == 0
    assert np.isnan(pixels[0, 0, 0])
    transform = np.eye(4)
    transform[:3, 3] = [100, -20, 30]
    fitted = fusion_camera_geometry(ct, pet, transform)
    np.testing.assert_allclose(fitted.origin_patient, [0, -20, 0])
    np.testing.assert_allclose([fitted.column_spacing, fitted.row_spacing, fitted.slice_spacing], [106, 26, 34])
    colors, alpha = pet_transfer_functions(10, 2, "hotIron", .8)
    assert alpha.GetValue(1) == 0 and alpha.GetValue(10) == pytest.approx(.8)
    assert colors.GetColor(10) == (1, 1, 1)
    with pytest.raises(ValueError):
        pet_transfer_functions(0, 2, "hotIron", .8)


@pytest.mark.parametrize("prepare", [False, True])
@pytest.mark.parametrize("limit", [3, 2048])
@pytest.mark.parametrize("minimum", [-950., -4096.])
def test_ct_padding_remains_transparent_in_a_wide_fusion_window(fusion_scene, prepare, limit, minimum):
    from voxplane.ui.volume_render_backend import create_transfer_functions
    from voxplane.volume_presets import VOLUME_PRESET_BY_ID

    workspace, source, _, _ = fusion_scene
    source.openVolumeView()
    view = workspace.activeViewport
    scene = view.scene
    pixels = np.full_like(scene.ct_volume.modality_pixels, minimum, dtype=np.float32)
    pixels[:, :, 0] = np.nan
    pixels[:, :, -1] = 50.
    padded = replace(scene, ct_volume=replace(scene.ct_volume, modality_pixels=pixels))
    view.accept_snapshot(padded)
    view.setCtPreset("general")
    view.setCtOpacity(1.)
    window = vtkGenericOpenGLRenderWindow()
    interactor = vtkGenericRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    widget = Mock()
    widget.GetRenderWindow.return_value = window
    backend = PetVolumeRenderBackend(widget, view)
    backend._texture_limit = limit

    def install():
        if prepare:
            func, args = backend.preparation_request(view.volume)
            backend.set_volume(view.volume, func(*args))
        else:
            backend.set_volume(view.volume)
        view.applyWindowPreset(-3000, 12000)

    def curve(mode):
        view.setVolumeMode(mode)
        backend.apply_display(view.display_state)
        return backend.layers[0].GetProperty().GetScalarOpacity()

    try:
        install()
        _, reference = create_transfer_functions(VOLUME_PRESET_BY_ID["general"], view.display_state.window, 1.)
        for mode in ("ct", "fusion", "pet"):
            opacity = curve(mode)
            texture = backend._buffers[0][1]
            assert max(texture.shape) <= limit
            fill = float(texture.min())
            assert fill < minimum and reference.GetValue(fill) > 0
            assert opacity.GetValue(fill) == 0
            for value in (minimum, -900., 0., 50., 1500.):
                expected = 0 if mode == "pet" else reference.GetValue(value)
                assert opacity.GetValue(value) == pytest.approx(expected, abs=1e-10)
        assert np.isnan(pixels[:, :, 0]).all()

        # The very same intensity can be real in a replacement series.
        valid = np.nan_to_num(pixels, nan=fill)
        view.accept_snapshot(replace(scene, ct_volume=replace(scene.ct_volume, modality_pixels=valid)))
        install()
        assert curve("ct").GetValue(fill) == pytest.approx(reference.GetValue(fill))
        view.accept_snapshot(padded)
        install()
        assert curve("ct").GetValue(fill) == 0
    finally:
        backend.dispose()


def test_fusion_volume_window_is_independent_of_source(fusion_scene):
    workspace, source, renderer, requests = fusion_scene
    source.openVolumeView()
    view = workspace.activeViewport
    source_window = source.ctCenter, source.ctWidth
    view.applyWindowPreset(50, 900)
    assert view.windowWidth == 900
    assert (source.ctCenter, source.ctWidth) == source_window and not source.ctInverted
    source.setCtWindow(20, 600)
    source.handleRenderResult(renderer.render(requests[-1]))
    assert (view.windowCenter, view.windowWidth) == (50, 900)
    workspace.closeTab(source._tab_config.tab_id)
    assert view.windowWidth == 900
    view.reset_all_view_state()
    assert view.windowWidth == 1500


def test_window_drag_uses_the_new_ct_values_after_a_fusion_snapshot_change(fusion_scene):
    workspace, source, _, _ = fusion_scene
    source.openVolumeView()
    view = workspace.activeViewport
    workspace.activeTab.toolController.activateTool("window")

    def drag(span):
        prior = view.windowCenter
        view.begin_drag((160, 100), (320, 200))
        view.update_drag((160, 140))
        view.end_drag()
        assert prior - view.windowCenter == pytest.approx(span / 10)

    pixels = view.volume.modality_pixels
    extent = float(np.nanmax(pixels)) - float(np.nanmin(pixels))
    assert extent > 0
    drag(extent)
    updated = replace(view.volume, modality_pixels=pixels * 2)
    view.accept_snapshot(replace(view.scene, ct_volume=updated))
    drag(extent * 2)

    # The scalar range from the PET layer must not drive the CT gesture.
    from voxplane.ui.pet_volume_render_backend import _prepare_fusion_textures
    newest = replace(view.volume, modality_pixels=pixels * 3)
    view.accept_snapshot(replace(view.scene, ct_volume=newest))
    view.cache_window_range(_prepare_fusion_textures(newest, view.scene.pet_volume, None))
    assert view._window_scalar_range == pytest.approx(extent * 3)
    drag(extent * 3)
