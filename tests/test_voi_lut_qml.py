"""Check the presented QML grayscale as well as the source samples and window intent."""
import numpy as np
from pydicom.dataset import Dataset
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest

from test_dicom_tags import make_dicom, qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import click, find, type_text
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.model import WindowLevel


TABLE = [0, 1, 4, 16, 255, 255, 255, 255]
MANUAL = [0, 31, 63, 95, 127, 159, 191, 223]
STRIPES = np.tile(np.repeat(np.arange(8, dtype="<u2"), 8), (64, 1))


def write_series(folder):
    folder.mkdir()
    for index in range(3):
        path = folder / f"{index}.dcm"
        ds = make_dicom(path, index + 1)
        del ds.WindowCenter, ds.WindowWidth, ds.NumberOfFrames
        ds.PatientID = "DEMO"
        ds.PixelSpacing = [1, 1]
        ds.RescaleIntercept = 0
        ds.PixelData = STRIPES.tobytes()
        lut = Dataset()
        lut.LUTDescriptor = [8, 0, 8]
        lut.add_new(0x00283006, "OW", np.array(TABLE, "<u2").tobytes())
        ds.VOILUTSequence = [lut]
        ds.save_as(path, enforce_file_format=True)
    return list(DicomFolderScanner().scan(folder))[-1]


def assert_stripes(window, item, path, expected):
    QTest.qWait(100)
    shot = window.grabWindow()
    assert shot.save(str(path))
    # The test image is square. Montage uses PreserveAspectFit in a non-square tile.
    side = min(item.width(), item.height())
    samples = []
    for i in range(8):
        x = item.width() / 2 + side * ((i + .5) / 8 - .5)
        pos = item.mapToScene(QPointF(x, item.height() / 2)) * shot.devicePixelRatio()
        samples.append(shot.pixelColor(pos.toPoint()).red())
    np.testing.assert_allclose(samples, expected, atol=1, rtol=0)


def test_source_lut_survives_navigation_inversion_and_window_reset(scene, tmp_path):
    window, app, warnings = scene
    window.resize(1440, 900)
    app.panelController.acceptPacsImport(write_series(tmp_path / "slices"))
    workspace = app.workspaceController
    wait_until(lambda: workspace.activeViewport is not None and bool(workspace.activeViewport.imageSource))
    stack = workspace.activeViewport

    for mode in ("stack", "montage"):
        if mode == "montage":
            click(window, find(window, "openView-montage"))
            wait_until(lambda: workspace.activeTabType == "montage" and workspace.activeViewport.hasWindow)
        view = workspace.activeViewport
        view._tool_controller.activateTool("window")
        if mode == "stack":
            view.setSliceIndex(1)
            wait_until(lambda: view._frame_meta.slice_index == 1)
            name = "dicomPixelLayer"
        else:
            wait_until(lambda: len(view._display_frames) == 3)
            name = "montageSliceImage-1"

        def check(stage, expected):
            wait_until(lambda: not app.render_service._active and not app.render_service._pending)
            item = find(window, name)
            assert view.voiLutActive == (stage != "manual")
            if mode == "stack":
                assert bool(view.scalarDisplay) == (stage == "manual")
            assert_stripes(window, item, tmp_path / f"{mode}-{stage}.png", expected)
            values = view._modality_pixel if mode == "stack" else view._display_values[1]
            np.testing.assert_array_equal(values, STRIPES)

        check("source", TABLE)
        click(window, find(window, "invertWindowButton"))
        assert view.inverted
        check("inverted", 255 - np.array(TABLE))
        click(window, find(window, "invertWindowButton"))
        type_text(window, find(window, "windowCenterInput"), "4")
        type_text(window, find(window, "windowWidthInput"), "8")
        click(window, find(window, "applyWindowValues"))
        wait_until(lambda: view.viewport_state.window == WindowLevel(4, 8))
        check("manual", MANUAL)
        click(window, find(window, "activeToolReset"))
        wait_until(lambda: view.viewport_state.window == view._baseline_window)
        check("reset", TABLE)

    # Opening a source-mapped tile must also replace a prior manual stack window.
    stack.applyWindowPreset(4, 8)
    wait_until(lambda: not stack.render_pending and not stack.voiLutActive)
    view.openSlice(2)
    wait_until(lambda: workspace.activeViewport is stack and stack._frame_meta.slice_index == 2)
    assert_stripes(window, find(window, "scalarDisplayFallback"), tmp_path / "opened.png", TABLE)
    assert not warnings, warnings


def test_mixed_series_window_choice_roundtrips_at_same_numeric_values(qt_app, tmp_path):
    from pydicom import dcmread
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider

    folder = tmp_path / "mixed"
    write_series(folder)
    first = folder / "0.dcm"
    ds = dcmread(first)
    ds.WindowCenter, ds.WindowWidth = 4, 8
    ds.save_as(first, enforce_file_format=True)
    snapshot = list(DicomFolderScanner().scan(folder))[-1]
    app = AppController(DicomImageProvider(), settings_path=False)
    workspace = app.workspaceController
    manager = app.workspaceDocumentController
    path = tmp_path / "lut.voxworkspace"

    def check(index, source):
        view = workspace.activeViewport
        wait_until(lambda: view._frame_meta and view._frame_meta.slice_index == index and not view.render_pending)
        assert view.current_window == WindowLevel(4, 8)
        assert view.voiLutActive == source
        image = app._image_provider._images[view.viewportId]
        values = [image.pixelColor(i, 32).red() for i in range(4, 64, 8)]
        linear = [0, 36, 72, 109, 145, 182, 218, 255] if index == 0 else MANUAL
        assert values == (TABLE if source else linear)
        return view

    def reopen():
        assert manager.save_to(path)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        assert manager.restore_from(path)
        wait_until(lambda: not manager.busy, timeout=20000)
        assert not manager.isError, manager.message

    try:
        app.panelController.acceptPacsImport(snapshot)
        wait_until(lambda: workspace.activeViewport is not None)
        check(0, False).setSliceIndex(1)
        check(1, True)
        reopen()
        check(1, True).applyWindowPreset(4, 8)
        check(1, False).setSliceIndex(2)
        check(2, False)
        reopen()
        check(2, False).reset_all_view_state(reset_slice=False)
        check(2, True)
    finally:
        app.shutdown()
