"""Exercise failure propagation without depending on a working GPU/driver."""
from dataclasses import replace
from unittest.mock import Mock

import pytest
from vtkmodules.vtkCommonCore import vtkOutputWindow
from vtkmodules.vtkRenderingUI import vtkGenericRenderWindowInteractor

from voxplane.ui.volume_render_backend import VolumeRenderBackend
from test_volume_view import volume


def backend():
    b = VolumeRenderBackend.__new__(VolumeRenderBackend)
    b.volume = object()
    b._error = False
    b._error_details = []
    b._initialized = False
    b._texture_caps = {}
    b.window = Mock()
    b.window.GetSize.return_value = (2400, 1600)
    b.widget = Mock()
    b.mapper = Mock()
    b.marker = Mock()
    b.apply_display = Mock()
    b.apply_mask = Mock()
    b.apply_state = Mock()
    return b


def test_unsupported_opengl_stops_before_drawing():
    b = backend()
    b.window.SupportsOpenGL.return_value = False
    with pytest.raises(RuntimeError, match='OpenGL'):
        b.render(None)
    b.window.Render.assert_not_called()
    assert not b._initialized


@pytest.mark.parametrize('kind', ['vtkOSOpenGLRenderWindow', 'vtkEGLRenderWindow'])
def test_headless_fallback_is_rejected_before_native_initialization(kind):
    b = backend()
    b.window.GetClassName.return_value = kind
    # OSMesa reports support even when its dynamically loaded DLL is missing.
    b.window.SupportsOpenGL.return_value = True
    with pytest.raises(RuntimeError, match='OpenGL'):
        b.render(None)
    b.window.SupportsOpenGL.assert_not_called()
    b.widget.Initialize.assert_not_called()
    b.window.Render.assert_not_called()
    assert not b._initialized


def test_nested_shader_error_is_not_reported_as_a_successful_frame():
    b = backend()
    output = vtkOutputWindow.GetInstance()
    b.window.Render.side_effect = lambda: output.DisplayErrorText('shader compilation failed')
    with pytest.raises(RuntimeError, match='shader compilation failed'):
        b.render(None)
    b._error = False
    output.DisplayErrorText('unrelated render')
    assert not b._error  # scoped observer was removed even after failure


@pytest.mark.parametrize("enabled", [True, False])
def test_only_draw_after_initial_camera_is_ready(enabled):
    b = backend()
    interactor = vtkGenericRenderWindowInteractor()
    interactor.SetEnableRender(enabled)
    b.window.GetInteractor.return_value = interactor
    frames = []

    def initialize():
        # QVTK's Initialize requests a render using the current camera.
        if interactor.GetEnableRender():
            b.window.Render()

    b.widget.Initialize.side_effect = initialize
    b.window.Render.side_effect = lambda: frames.append(b.apply_state.call_count)
    b.render(None)
    assert frames == [1]
    assert interactor.GetEnableRender() == enabled
    b.render(None)
    assert frames == [1, 2]
    b.widget.Initialize.assert_called_once()


def test_interactor_render_setting_restored_after_initialize_exception():
    b = backend()
    interactor = vtkGenericRenderWindowInteractor()
    b.window.GetInteractor.return_value = interactor
    b.widget.Initialize.side_effect = RuntimeError('could not initialize')
    with pytest.raises(RuntimeError, match='could not initialize'):
        b.render(None)
    assert interactor.GetEnableRender()
    b.window.Render.assert_not_called()
    assert not b._initialized


def test_initialization_error_prevents_first_draw():
    b = backend()
    b.widget.Initialize.side_effect = lambda: b._on_error(None, 'ErrorEvent', 'context creation failed')
    with pytest.raises(RuntimeError, match='context creation failed'):
        b.render(None)
    assert not b._initialized
    b.window.Render.assert_not_called()


@pytest.mark.parametrize('size, expected', [((640, 480), 1), ((2000, 2000), 2), ((8000, 8000), 4)])
def test_screen_ray_budget_is_stable_without_changing_voxel_sampling(size, expected):
    b = backend()
    b.window.GetSize.return_value = size
    for interactive in (False, True, False):
        b.render(None, interactive)
        b.mapper.SetImageSampleDistance.assert_called_with(expected)
    b.mapper.SetSampleDistance.assert_not_called()
    b.mapper.SetInputData.assert_not_called()


@pytest.mark.parametrize("failure", ["headless", "unsupported", "initialize", "texture"])
def test_capacity_probe_does_not_draw_or_hide_failures(failure):
    b = backend()
    b.volume = None
    interactor = vtkGenericRenderWindowInteractor()
    interactor.EnableRenderOn()
    b.window.GetInteractor.return_value = interactor
    b.window.GetClassName.return_value = "vtkEGLRenderWindow" if failure == "headless" else "vtkCocoaRenderWindow"
    b.window.SupportsOpenGL.return_value = failure != "unsupported"
    output = vtkOutputWindow.GetInstance()
    if failure == "initialize":
        b.widget.Initialize.side_effect = RuntimeError("initialize failed")
    if failure == "texture":
        b._read_texture_limit = lambda: output.DisplayErrorText("capacity error")
    expected = {"initialize": "initialize failed", "texture": "capacity error"}.get(failure, "OpenGL")
    with pytest.raises(RuntimeError, match=expected):
        b.probe_texture_capacity(object())
    assert interactor.GetEnableRender() and b.volume is None
    b.window.Render.assert_not_called()
    b.mapper.SetInputData.assert_not_called()
    b.apply_state.assert_not_called()
    b._error = False
    output.DisplayErrorText("unrelated error")
    assert not b._error


def test_small_first_draw_retries_failed_capacity_check_before_rendering(volume):
    b = backend()
    b.volume = volume
    output = vtkOutputWindow.GetInstance()
    b._read_texture_limit = lambda: output.DisplayErrorText("capacity query failed")
    with pytest.raises(RuntimeError, match="capacity query failed"):
        b.render(None)
    b.window.Render.assert_not_called()

    b._read_texture_limit = Mock(return_value=3)
    b._can_allocate_texture = Mock(return_value=True)
    assert b.render(None) is False  # the oversized input must be prepared again
    b._read_texture_limit.assert_called_once()
    b._can_allocate_texture.assert_called_once_with((3, 3, 3))
    assert b.texture_limit_for(volume) == 3
    b.widget.Initialize.assert_called_once()
    b.window.Render.assert_not_called()


@pytest.mark.parametrize("limit", [None, -1])
def test_unreported_device_limit_without_error_does_not_loop_on_initial_probe(volume, limit):
    b = backend()
    b._PROBE_MIN_BYTES = 1
    b._read_texture_limit = Mock(return_value=limit)
    assert b.needs_texture_probe(volume)
    b.probe_texture_capacity(volume)
    assert not b.needs_texture_probe(volume)
    b.volume = volume
    assert b.render(None)
    b._read_texture_limit.assert_called_once()
    b.widget.Initialize.assert_called_once()
    b.window.Render.assert_called_once()


def test_proxy_error_for_a_new_shape_keeps_only_previously_confirmed_shapes(volume):
    b = backend()
    b._read_texture_limit = Mock(return_value=5)
    b._can_allocate_texture = Mock(return_value=True)
    b.probe_texture_capacity(volume)
    next_grid = replace(volume, geometry=replace(volume.geometry, columns=4),
                        modality_pixels=volume.modality_pixels[:, :, :4].copy())

    def faulty_proxy(shape):
        vtkOutputWindow.GetInstance().DisplayErrorText("new grid failed")
        return True

    b._can_allocate_texture = Mock(side_effect=faulty_proxy)
    b.volume = next_grid
    with pytest.raises(RuntimeError, match="new grid failed"):
        b.render(None)
    b.window.Render.assert_not_called()
    b.volume = volume
    assert b.render(None)
    b._can_allocate_texture.assert_called_once_with(next_grid.modality_pixels.shape)

    b.volume = next_grid
    b._can_allocate_texture = lambda shape: max(shape) <= 3
    assert b.render(None) is False
    assert b.texture_limit_for(next_grid) == 3
    b._read_texture_limit.assert_called_once()
    b.window.Render.assert_called_once()


@pytest.mark.parametrize("mode", ["ct_mr", "pet", "fusion"])
def test_active_ray_cast_actor_rejects_invalid_fragments_without_a_device(mode):
    from vtkmodules.vtkCommonCore import reference
    from vtkmodules.vtkRenderingOpenGL2 import vtkGenericOpenGLRenderWindow
    from voxplane.ui.pet_volume_render_backend import PetVolumeRenderBackend
    from voxplane.ui.standalone_pet_volume_backend import StandalonePetVolumeBackend

    window = vtkGenericOpenGLRenderWindow()
    interactor = vtkGenericRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    widget = Mock()
    widget.GetRenderWindow.return_value = window
    factory = {"ct_mr": VolumeRenderBackend, "pet": StandalonePetVolumeBackend,
               "fusion": PetVolumeRenderBackend}[mode]
    backend = factory(widget) if mode == "ct_mr" else factory(widget, Mock())
    try:
        # Fusion replaces the base actor. Only the active actor's shader is used.
        prop = backend.actor.GetShaderProperty()
        for i in range(prop.GetNumberOfShaderReplacements()):
            if prop.GetNthShaderReplacementTypeAsString(i) != "Fragment":
                continue
            name, before, source, every = map(reference, ("", False, "", False))
            prop.GetNthShaderReplacement(i, name, before, source, every)
            if str(name) == "//VTK::Shading::Init":
                assert before and str(name) in str(source)
                assert all(token in str(source) for token in
                           ("ip_textureCoords", "g_lengthStep", "g_terminatePointMax", "discard"))
                break
        else:
            pytest.fail("No pre-sampling check on the active volume actor")
    finally:
        backend.dispose()
