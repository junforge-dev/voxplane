"""Compare the production CT renderer with Slicer's own six matching presets.

Run after validate_cpr_slicer.py (same CPR_VALIDATION_ROOT). Run once in
VoxPlane's Python and again with Slicer --no-main-window --python-script.
The two processes exchange camera settings and verify the source independently.
Only aggregate statistics leave the local render directory.
"""

import hashlib
import json
import os
from pathlib import Path
import sys
import traceback

import numpy as np


PRESETS = {
    "aaa": "CT-AAA", "cardiac": "CT-Cardiac", "muscle": "CT-Muscle",
    "bones": "CT-Bone", "lung2": "CT-Lung", "carotid": "CT-Coronary-Arteries-3",
}


def digest(data):
    return hashlib.sha256(np.ascontiguousarray(data, dtype="<f4")).hexdigest()


def properties(prop):
    def nodes(curve, size):
        result = []
        for i in range(curve.GetSize()):
            node = [0.] * size
            curve.GetNodeValue(i, node)
            result.append(node)
        return result

    return dict(
        colors=nodes(prop.GetRGBTransferFunction(), 6),
        opacity=nodes(prop.GetScalarOpacity(), 4),
        lighting=[prop.GetAmbient(), prop.GetDiffuse(), prop.GetSpecular(),
                  prop.GetSpecularPower(), prop.GetScalarOpacityUnitDistance(),
                  prop.GetShade(), prop.GetInterpolationType()],
    )


def pixels(window):
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter

    capture = vtkWindowToImageFilter()
    capture.SetInput(window)
    capture.ReadFrontBufferOff()
    capture.ShouldRerenderOff()
    capture.Update()
    image = capture.GetOutput()
    w, h, _ = image.GetDimensions()
    assert (w, h) == tuple(window.GetSize())
    return vtk_to_numpy(image.GetPointData().GetScalars()).reshape(h, w, 3).copy()


def preset_ids(name):
    # The oblique ramp has no bright structures for the vascular presets.
    return ("cardiac", "lung2") if name == "oblique" else tuple(PRESETS)


def capture_viewer(case, folder):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from render_ct_presets import CaptureWidget
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.core.volume_view import VolumeViewState
    from voxplane.model.volume_models import VolumeDisplayState
    from voxplane.ui.volume_render_backend import VolumeRenderBackend
    from voxplane.ui.window_geometry import requested_test_screen
    from voxplane.volume_presets import VOLUME_PRESETS

    paths = list(map(Path, case["files"]))
    scan = list(DicomFolderScanner().scan_files(paths, folder=paths[0].parent))[-1]
    series, = scan.series
    volume = VolumeManager().get_or_build(series)
    assert volume.pixel_value_meta.unit == "HU"
    assert digest(volume.modality_pixels) == case["source_digest"]
    np.testing.assert_array_equal(volume.geometry.voxel_to_patient, case["kji_to_lps"])
    app = QApplication.instance()
    screen = requested_test_screen() or app.primaryScreen()
    widget = CaptureWidget()
    widget.setAttribute(Qt.WA_ShowWithoutActivating)
    widget.resize(384, 320)
    widget.setScreen(screen)
    widget.move(screen.availableGeometry().center() - widget.rect().center())
    widget.show()
    app.processEvents()
    assert app.screenAt(widget.frameGeometry().center()) == screen
    print(screen.name(), widget.frameGeometry(), flush=True)
    backend = VolumeRenderBackend(widget)
    scene = dict(source=case["source_digest"], presets={})
    try:
        backend.set_volume(volume)
        for key in preset_ids(case["name"]):
            preset = next(p for p in VOLUME_PRESETS if p.preset_id == key)
            display = VolumeDisplayState(key, preset.default_window)
            assert backend.render(VolumeViewState(), False, display)
            if backend.marker.GetEnabled():
                backend.marker.SetEnabled(False)
                assert backend.render(VolumeViewState(), False, display)
            camera = backend.renderer.GetActiveCamera()
            assert camera.GetParallelProjection() and not backend._preview_grids
            settings = dict(position=camera.GetPosition(), focal=camera.GetFocalPoint(),
                            up=camera.GetViewUp(), clipping=camera.GetClippingRange(),
                            scale=camera.GetParallelScale(), size=backend.window.GetSize(),
                            step=backend.mapper.GetSampleDistance())
            assert scene.setdefault("camera", settings) == settings
            scene["presets"][key] = properties(backend.properties)
            np.save(folder / (key + ".npy"), pixels(backend.window))
    finally:
        backend.dispose()
        widget.close()
        app.processEvents()
    (folder / "scene.json").write_text(json.dumps(scene))


def compare_pixels(viewer, reference):
    assert viewer.shape == reference.shape and viewer.ndim == 3 and viewer.shape[2] == 3
    left, right = (image.max(axis=-1) > 25 for image in (viewer, reference))
    assert left.any() and right.any(), "Empty rendering"
    union = left | right
    diff = np.abs(viewer.astype(np.int16) - reference.astype(np.int16))
    return dict(samples=int(union.sum()), all_mae=float(diff.mean()),
                foreground_mae=float(diff[union].mean()),
                foreground_p99=float(np.percentile(diff[union], 99)),
                iou=float((left & right).sum() / union.sum()))


def compare_slicer(case, folder, retired):
    import pydicom
    import slicer
    import vtk
    from DICOMScalarVolumePlugin import DICOMScalarVolumePluginClass

    def position(path):
        ds = pydicom.dcmread(path, stop_before_pixels=True)
        u, v = np.asarray(ds.ImageOrientationPatient, float).reshape(2, 3)
        return np.cross(u, v) @ np.asarray(ds.ImagePositionPatient, float)

    scene = json.loads((folder / "scene.json").read_text())
    assert scene["source"] == case["source_digest"]
    assert set(scene["presets"]) == set(preset_ids(case["name"]))
    spec = scene["camera"]
    slicer.mrmlScene.Clear(0)
    paths = sorted(case["files"], key=position)
    node = DICOMScalarVolumePluginClass().loadFilesWithSeriesReader("GDCM", paths, "test")
    assert node and not node.GetParentTransformNode()
    data = slicer.util.arrayFromVolume(node)
    assert digest(data) == scene["source"]
    matrix = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(matrix)
    grid = np.array([[matrix.GetElement(i, j) for j in range(4)] for i in range(4)])
    flip = np.diag([-1., -1., 1., 1.])
    delta = (flip @ grid[:, [2, 1, 0, 3]]) - np.array(case["kji_to_lps"])
    corners = np.indices((2, 2, 2)).reshape(3, 8).T * (np.array(data.shape) - 1)
    position_error = float(np.max(abs(np.column_stack((corners, np.ones(8))) @ delta.T)))
    assert position_error < .001

    renderer = vtk.vtkRenderer()
    window = vtk.vtkRenderWindow()
    window.SetShowWindow(False)
    window.SetOffScreenRendering(True)
    window.SetMultiSamples(0)
    window.SetSize(*spec["size"])
    window.AddRenderer(renderer)
    renderer.SetBackground(2 / 255, 7 / 255, 14 / 255)
    mapper = vtk.vtkOpenGLGPUVolumeRayCastMapper()
    mapper.SetAutoAdjustSampleDistances(False)
    mapper.SetLockSampleDistanceToInputSpacing(False)
    mapper.SetBlendModeToComposite()
    mapper.SetSampleDistance(spec["step"])
    mapper.SetImageSampleDistance(1.)
    mapper.SetInputData(node.GetImageData())
    actor = vtk.vtkVolume()
    actor.SetMapper(mapper)
    actor.SetUserMatrix(matrix)
    renderer.AddVolume(actor)
    camera = renderer.GetActiveCamera()
    camera.ParallelProjectionOn()
    camera.SetPosition(*(flip[:3, :3] @ spec["position"]))
    camera.SetFocalPoint(*(flip[:3, :3] @ spec["focal"]))
    camera.SetViewUp(*(flip[:3, :3] @ spec["up"]))
    camera.SetParallelScale(spec["scale"])
    camera.SetClippingRange(*spec["clipping"])
    rows = []
    try:
        for key, expected in scene["presets"].items():
            preset = slicer.modules.volumerendering.logic().GetPresetByName(PRESETS[key])
            prop = preset.GetVolumeProperty()
            for kind, values in properties(prop).items():
                np.testing.assert_allclose(values, expected[kind], rtol=0., atol=1e-6)
            actor.SetProperty(prop)
            window.Render()
            assert not window.GetShowWindow()
            metrics = compare_pixels(np.load(folder / (key + ".npy")), pixels(window))
            rows.append(dict(preset=key, slicer=PRESETS[key], position_error_mm=position_error,
                             size=spec["size"], **metrics))
            print(case["name"], key, metrics, flush=True)
        return rows
    finally:
        # Cocoa's viewWillMoveToWindow calls into VTK when the autorelease
        # pool drains. Keep the render window alive through that event.
        retired.append(window)
        renderer.RemoveAllViewProps()
        window.RemoveRenderer(renderer)
        window.Finalize()


def check(rows):
    """Local regression bounds for these fixed fixtures, not clinical tolerances."""
    assert rows, "Missing render comparisons"
    for case, results in rows.items():
        assert sorted(row["preset"] for row in results) == sorted(preset_ids(case))
        for row in results:
            assert row["foreground_mae"] <= 1 and row["iou"] >= .98, (case, row)


def run(root, stage):
    cases = json.loads((root / "manifest.json").read_text())["cases"]
    names = [case["name"] for case in cases]
    assert len(set(names)) == len(names)
    assert {"native", "oblique"} <= set(names) <= {"native", "oblique", "public-cta"}
    output = root / "render-comparison"
    if stage == "viewer":
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        if sys.platform == "darwin":
            QApplication.setAttribute(Qt.AA_PluginApplication)
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        for case in cases:
            folder = output / case["name"]
            folder.mkdir(parents=True, exist_ok=True)
            capture_viewer(case, folder)
        return
    if stage != "slicer":
        raise ValueError("Expected viewer or slicer stage")
    import qt
    import slicer
    import vtk

    retired = []
    code = 1
    try:
        rows = {c["name"]: compare_slicer(c, output / c["name"], retired) for c in cases}
        report = dict(slicer=slicer.app.applicationVersion, vtk=vtk.vtkVersion.GetVTKVersion(), cases=rows)
        (output / "report.json").write_text(json.dumps(report, indent=2))
        check(rows)
        code = 0
    except Exception:
        traceback.print_exc()

    def finish():
        retired.clear()
        qt.QTimer.singleShot(100, lambda: slicer.app.exit(code))

    qt.QTimer.singleShot(250, finish)


if __name__ == "__main__":
    stage = os.getenv("VOLUME_VALIDATION_STAGE", "viewer")
    try:
        run(Path(os.environ["CPR_VALIDATION_ROOT"]).resolve(), stage)
    except Exception:
        if stage != "slicer":
            raise
        import slicer
        traceback.print_exc()
        slicer.app.exit(1)
