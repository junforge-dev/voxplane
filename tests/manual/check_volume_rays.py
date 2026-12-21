"""Exercise oblique proxy edges on a software driver. Explicit pytest target only."""
import os
import sys


def test_mesa_volume_ray_entry():
    # Do not run the driver-specific reproducer on a physical GPU.
    assert os.environ.get("GALLIUM_DRIVER") == "llvmpipe"
    assert ((sys.platform == "win32" and os.environ.get("VOXPLANE_TEST_OPENGL_DIR"))
            or (sys.platform == "linux" and os.environ.get("LIBGL_ALWAYS_SOFTWARE") == "1"))
    import numpy as np
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkUnsignedCharArray
    from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPiecewiseFunction
    from vtkmodules.vtkCommonMath import vtkMatrix4x4
    from vtkmodules.vtkRenderingCore import vtkColorTransferFunction, vtkRenderer, vtkRenderWindow, vtkVolume
    from vtkmodules.vtkRenderingVolumeOpenGL2 import vtkOpenGLGPUVolumeRayCastMapper

    from voxplane.ui.volume_ray import guard_volume_rays

    win = vtkRenderWindow()
    win.SetOffScreenRendering(True)
    win.SetShowWindow(False)
    win.SetMultiSamples(0)
    win.SetSize(251, 187)
    renderer = vtkRenderer()
    win.AddRenderer(renderer)
    try:
        win.Render()
        assert "llvmpipe" in win.ReportCapabilities().lower()
        # An anterior view of a small oblique volume. Two nearly edge-on
        # faces intersect pixel centers on some Mesa versions.
        grid = vtkImageData()
        grid.SetDimensions(96, 96, 64)
        z, y, x = np.ogrid[-32:32, -48:48, -48:48]
        sphere = (x*x + y*y + z*z < 28**2).astype(np.float32)
        grid.GetPointData().SetScalars(numpy_to_vtk(sphere.ravel(), deep=True))
        mapper = vtkOpenGLGPUVolumeRayCastMapper()
        mapper.SetInputData(grid)
        mapper.SetAutoAdjustSampleDistances(False)
        mapper.SetLockSampleDistanceToInputSpacing(False)
        mapper.SetSampleDistance(0.25)
        actor = vtkVolume()
        actor.SetMapper(mapper)
        opacity = vtkPiecewiseFunction()
        opacity.AddPoint(0, 0)
        opacity.AddPoint(1, 1)
        gray = vtkColorTransferFunction()
        gray.AddRGBPoint(0, 0, 0, 0)
        gray.AddRGBPoint(1, 1, 1, 1)
        actor.GetProperty().SetColor(gray)
        actor.GetProperty().SetScalarOpacity(opacity)
        c, s = np.cos(.12), np.sin(.12)
        matrix = vtkMatrix4x4()
        matrix.DeepCopy((.13672*c, 0, -.18*s, -18,
                         0, .13672, 0, 24,
                         .13672*s, 0, .18*c, 36,
                         0, 0, 0, 1))
        actor.SetUserMatrix(matrix)
        renderer.AddVolume(actor)
        camera = renderer.GetActiveCamera()
        camera.ParallelProjectionOn()
        camera.SetPosition(-12.23127, -12.67953, 42.40666)
        camera.SetFocalPoint(-12.23127, 30.4942, 42.40666)
        camera.SetViewUp(0, 0, 1)
        camera.SetParallelScale(7.367659)
        camera.SetClippingRange(10.793432, 75.554022)
        guard_volume_rays(actor)
        shader = actor.GetShaderProperty()
        # An independent test-only stop prevents a broken guard from
        # wedging the test. Mark a runaway ray magenta.
        shader.AddFragmentShaderReplacement(
            "while (!g_exit)", True,
            "int visits = 0; while (!g_exit && ++visits < 4096)", False)
        shader.AddFragmentShaderReplacement(
            "return g_fragColor;", True,
            "if (visits >= 4096) g_fragColor = vec4(1.0, 0.0, 1.0, 1.0); return g_fragColor;", False)

        def draw():
            win.Render()
            data = vtkUnsignedCharArray()
            assert win.GetRGBACharPixelData(0, 0, 250, 186, 0, data)
            rgb = vtk_to_numpy(data).reshape(187, 251, 4)[:, :, :3].copy()
            assert not np.any(np.all(rgb == (255, 0, 255), axis=2))
            return rgb

        before = draw()
        assert before[93, 125].min() > 200, (before[93, 125], before.max())
        # Make the check deterministic even on drivers without the edge
        # problem. Only the length metadata changes, never the actual step.
        hook = "//VTK::Clipping::Impl"
        shader.AddFragmentShaderReplacement(
            hook, True, hook + "\nif (distance(gl_FragCoord.xy, vec2(125.5,93.5)) < 0.5)"
            " { g_lengthStep = 0.0; }", False)
        after = draw()
        assert after[93, 125].max() == 0
        assert np.count_nonzero(np.any(before != after, axis=2)) == 1
    finally:
        renderer.RemoveAllViewProps()
        win.RemoveRenderer(renderer)
        win.Finalize()
