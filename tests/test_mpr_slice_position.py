"""Physical positions on a linear CT ramp, including an even-sized volume's midpoint."""
import numpy as np
import pytest
from PySide6.QtGui import QAccessible, QAccessibleActionInterface
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until, make_dicom
from test_series_sidebar import sidebar_scene
from test_tag_qml import find, click
from test_workspace_persistence import draw_length
from voxplane.core.dicom_scanner import _read_instance, _build_series_record
from voxplane.model import DicomFolderScanSnapshot, MeasurementKind, MprPlane


def ramp_series(path, depth=48):
    path.mkdir()
    y, x = np.mgrid[:64, :64]
    frames = []
    for z in range(depth):
        file = path / f"layer-{z:03}.dcm"
        ds = make_dicom(file, z + 1000)
        ds.NumberOfFrames = 1
        ds.InstanceNumber = z + 1
        ds.ImagePositionPatient = [-80, -100, -200 + 1.25 * z]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.PixelSpacing = [.703125, .703125]
        ds.FrameOfReferenceUID = "1.2.826.0.1.3680043.10.999.200"
        ds.SliceThickness = ds.SpacingBetweenSlices = 1.25
        ds.PatientID, ds.PatientName = "RAMP", "Linear^Ramp"
        ds.SeriesDescription = "Grid position check"
        ds.RescaleType = "HU"
        ds.WindowCenter, ds.WindowWidth = 140, 128
        ds.PixelData = (100 + 32*z + 8*y + 2*x).astype("<u2").tobytes()
        ds.save_as(file, enforce_file_format=True)
        frames.append(_read_instance(file))
    return _build_series_record(frames)


def open_ramp(app, path, mode, plane, depth=48):
    app.languageController.selectLanguage("en-US")
    record = ramp_series(path, depth)
    snapshot = DicomFolderScanSnapshot(path, depth, depth, 0, [record])
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    workspace = app.workspaceController
    workspace.createTab(record.series_instance_uid, "Ramp", mode)
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    tab = workspace.activeTab
    if mode == "2d":
        tab.twoDLayout.setMode(0, plane)
    view = next(v for v in tab.viewports_by_id.values() if v.viewportType == plane)
    wait_until(lambda: view._frame_meta is not None and view.exportReady)
    return view


@pytest.mark.parametrize("mode", ["2d", "mpr"])
@pytest.mark.parametrize("plane,axis,center,target,initial_hu,target_hu", [
    ("axial", 2, -170.625, -170., 148, 164),
    ("coronal", 1, -77.8515625, -77.5, 128, 132),
    ("sagittal", 0, -57.8515625, -57.5, 131, 132),
])
def test_explicit_jump_to_nearest_sample(sidebar_scene, tmp_path, mode, plane, axis,
                                         center, target, initial_hu, target_hu):
    window, app, _, warnings = sidebar_scene
    view = open_ramp(app, tmp_path / "ramp", mode, plane)
    index = view.sliceIndex

    def sample():
        pixels = view._modality_pixel
        return (view._plane_geometry.frame.center_patient[axis],
                pixels[pixels.shape[0] // 2, pixels.shape[1] // 2])

    assert sample() == pytest.approx((center, initial_hu))
    position = str(index + .5)
    before = view.overlayInfo["sliceIndex"]
    draw_length(view)
    text = view.textAnnotationController
    text.setAnnotationText("Between samples")
    text.addAnnotation(5, 5, 10, 10)
    assert text.annotationItems and view._measure_controller.measurementItems
    if mode == "2d":
        button = find(window, "sliceJumpButton")
        description = QAccessible.queryAccessibleInterface(button).text(QAccessible.Description)
        click(window, button)
        assert find(window, "sliceNumberInput").property("text") == str(index + 1)
        click(window, find(window, "sliceJumpApply"))
    else:
        view.setSliceIndex(index)
    wait_until(lambda: view.exportReady)
    assert sample() == pytest.approx((target, target_hu))
    assert before == position
    if mode == "2d":
        assert position in description
        assert button.property("text") == str(index + 1)
    assert view.overlayInfo["sliceIndex"] == str(index + 1)
    assert not text.annotationItems and not view._measure_controller.measurementItems
    assert text.hasAnnotations and view._measure_controller._measurements
    selected = view._modality_pixel.copy()
    for number in (index - 1, index):
        view.setSliceIndex(number)
        wait_until(lambda: view.exportReady and view._frame_meta.slice_index == number)
    np.testing.assert_array_equal(view._modality_pixel, selected)
    assert sample() == pytest.approx((target, target_hu))
    # Reselecting an actual grid point must not start another render.
    revision = view.imageSource
    view.setSliceIndex(index)
    QTest.qWait(20)
    assert view.exportReady and view.imageSource == revision
    assert not warnings, warnings


@pytest.mark.parametrize("mode", ["2d", "mpr"])
@pytest.mark.parametrize("depth,first,steps,target", [
    (48, 24, 1, 24), (48, 24, -1, 23), (48, 24, 2, 25), (49, 24, 1, 25),
])
def test_wheel_visits_adjacent_samples_even_before_the_first_reply(
        sidebar_scene, tmp_path, mode, depth, first, steps, target):
    _, app, _, warnings = sidebar_scene
    view = open_ramp(app, tmp_path / "ramp", mode, "axial", depth)
    assert view.sliceIndex == first
    text = view.textAnnotationController
    for _ in range(abs(steps)):
        view.handleWheel(-120 if steps > 0 else 120, 0, 0, 0, 0)
        assert view.render_pending and not view.exportReady
        assert view._measurement_context(3, 2, kind=MeasurementKind.LENGTH) is None
        text.addAnnotation(7., 7., 12., 12.)
    wait_until(lambda: view.exportReady)
    assert not text.hasAnnotations
    assert view.overlayInfo["sliceIndex"] == str(target + 1)
    assert view._plane_geometry.frame.center_patient[2] == pytest.approx(-200 + 1.25*target)
    assert view._modality_pixel[32, 32] == pytest.approx(32*target - 604)
    assert not warnings


@pytest.mark.parametrize("action", ["slider", "play"])
def test_relative_controls_do_not_skip_the_last_of_two_slices(sidebar_scene, tmp_path, action):
    window, app, _, warnings = sidebar_scene
    view = open_ramp(app, tmp_path / "ramp", "2d", "axial", 2)
    assert view.sliceIndex == 1 and view.overlayInfo["sliceIndex"] == "1.5"
    if action == "slider":
        slider = QAccessible.queryAccessibleInterface(find(window, "sliceControl"))
        slider.actionInterface().doAction(QAccessibleActionInterface.increaseAction())
    else:
        tab = app.workspaceController.activeTab
        tab.setPlaying(True)
        tab._phase_timer.stop()
        tab._handle_playback_timeout()
        tab._handle_playback_timeout()  # Queued frame has not been acknowledged yet.
        tab.pausePlayback()
    wait_until(lambda: view.exportReady)
    assert view.overlayInfo["sliceIndex"] == "2"
    assert view._modality_pixel[32, 32] == pytest.approx(-572)
    assert not warnings


@pytest.mark.parametrize("mode", ["2d", "mpr"])
def test_wheel_during_window_change_uses_the_same_plane(sidebar_scene, tmp_path, mode):
    _, app, _, warnings = sidebar_scene
    view = open_ramp(app, tmp_path / "ramp", mode, "axial")
    view.applyWindowPreset(120., 200.)
    view.handleWheel(-120, 0, 0, 0, 0)
    wait_until(lambda: view.exportReady)
    assert view.overlayInfo["sliceIndex"] == "25"
    assert view._modality_pixel[32, 32] == pytest.approx(164)
    assert not warnings


def test_two_axes_advance_before_either_reply(sidebar_scene, tmp_path):
    _, app, _, warnings = sidebar_scene
    axial = open_ramp(app, tmp_path / "ramp", "mpr", "axial")
    tab = app.workspaceController.activeTab
    side = next(v for v in tab.viewports_by_id.values() if v.viewportType == "coronal")
    side.setSliceIndex(34)
    axial.handleWheel(-120, 0, 0, 0, 0)
    wait_until(lambda: axial.exportReady and side.exportReady)
    assert axial._modality_pixel[32, 32] == pytest.approx(164.)
    for view in (axial, side):
        assert view._plane_geometry.frame.center_patient == pytest.approx(
            (-57.8515625, -100 + 34 * .703125, -170.))
    assert not warnings


@pytest.mark.parametrize("rotate", [False, True])
def test_jump_after_locate_uses_the_restored_grid(sidebar_scene, tmp_path, rotate):
    _, app, _, warnings = sidebar_scene
    view = open_ramp(app, tmp_path / "ramp", "mpr", "axial")
    tab = app.workspaceController.activeTab
    tab.activateViewport(view.viewportId)
    results = tab.measurementResults
    draw_length(view)
    key = results.items[0]["key"]
    if rotate:
        tab._handle_crosshair_rotation_requested(MprPlane.SAGITTAL, np.pi / 2)
        # This grid is 64 samples deep. The old 48-slice frame is still visible.
        tab.toolController.activateTool("scroll")
        assert app.shortcutController.activate("scroll-last", tab.toolController, tab)
        wait_until(lambda: view.exportReady)
        assert view.overlayInfo["sliceIndex"] == "64"
        assert view._plane_geometry.frame.center_patient[1] == pytest.approx(-100.)
    else:
        view.setSliceIndex(24)
        wait_until(lambda: view.exportReady)
    results.locate(key)
    wait_until(lambda: view.exportReady)
    assert view.overlayInfo["sliceIndex"] == "24.5"
    assert view._modality_pixel[32, 32] == pytest.approx(148.)
    assert view._measure_controller.measurementItems
    view.setSliceIndex(24)
    wait_until(lambda: view.exportReady)
    assert view.overlayInfo["sliceIndex"] == "25"
    assert view._modality_pixel[32, 32] == pytest.approx(164.)
    assert not view._measure_controller.measurementItems
    assert view._plane_geometry.frame.w_direction_patient == pytest.approx((0., 0., 1.))
    assert not warnings
