"""Exercise failure propagation without depending on a working GPU/driver."""
from unittest.mock import Mock

import pytest
from vtkmodules.vtkCommonCore import vtkOutputWindow
from vtkmodules.vtkRenderingUI import vtkGenericRenderWindowInteractor

from voxplane.ui.volume_render_backend import VolumeRenderBackend


def backend():
    b = VolumeRenderBackend.__new__(VolumeRenderBackend)
    b.volume = object()
    b._error = False
    b._error_details = []
    b._initialized = False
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
