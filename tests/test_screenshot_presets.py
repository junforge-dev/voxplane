import pytest
from PySide6.QtGui import QImage

def test_screenshot_validation():
    from voxplane.settings.screenshot_presets import validate_options
    assert validate_options({})['anonymous'] is True
    for raw in ({'scope':'bad'}, {'longEdge':511}, {'longEdge':True}, {'jpegQuality':101}, {'filenamePrefix':'../x'}, {'patientName':'x'}):
        with pytest.raises(ValueError): validate_options(raw)

def test_screenshot_encoding_size_and_metadata(qt_app, tmp_path):
    from voxplane.ui.controller.export_controller import ExportController
    from types import SimpleNamespace
    controller = ExportController(SimpleNamespace(activeViewport=None), None)
    controller._screenshot_options = {'format':'jpeg', 'size':'longEdge', 'longEdge':512, 'jpegQuality':90, 'revealAfter':False}
    image = QImage(400,200,QImage.Format_RGB32); image.fill(0xffcc3322); image.setText('Patient','private')
    target=tmp_path/'capture.jpg'
    controller._save_png(image,target)
    saved=QImage(str(target))
    assert (saved.width(),saved.height()) == (512,256)
    assert saved.textKeys() == []
    assert target.read_bytes().startswith(b'\xff\xd8')
    assert controller.message and "PNG" not in controller.message
    preview = controller.screenshotPreview
    preview.set_image(image, controller._screenshot_options, target)
    assert "JPEG" in preview.dimensions
    assert preview.save_to(tmp_path / "preview.jpg")
    assert controller.message and "PNG" not in controller.message
    assert (tmp_path / "preview.jpg").read_bytes().startswith(b'\xff\xd8')
    controller.shutdown()

from test_dicom_tags import qt_app


def test_direct_screenshot_rechecks_destination_after_encoding(qt_app, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from voxplane.ui.controller.export_controller import ExportController
    from voxplane.i18n import localize, message

    target = tmp_path / "PRIVATE.png"
    controller = ExportController(SimpleNamespace(activeViewport=None), None)
    original = QImage.save

    def save_and_claim(self, *args):
        encoded = original(self, *args)
        # Another import now owns what used to be a free destination.
        target.write_bytes(b"new source")
        return encoded

    def protect_source(path):
        if path.exists():
            raise ValueError(message("output.protectSource"))

    try:
        controller._check_output = protect_source
        monkeypatch.setattr(QImage, "save", save_and_claim)
        image = QImage(30, 20, QImage.Format_RGB32)
        image.fill(0xff887766)
        controller._save_png(image, target)
        assert target.read_bytes() == b"new source"
        assert controller.isError and not controller.resultPath
        assert controller.message == localize(message("output.protectSource"))
    finally:
        controller.shutdown()


def test_capture_tab_restores_layers_and_rejects_changed_source(sidebar_scene, monkeypatch, tmp_path):
    from PySide6.QtTest import QTest
    from test_dicom_tags import wait_until
    from test_tag_qml import find
    from voxplane.model import TabType
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'Capture', TabType.TWO_D)
    wait_until(lambda: ws.activeLoadState.status == 'ready', timeout=15000)
    center = find(window, 'centerPanel')
    wait_until(lambda: center.property('exportItem') is not None)
    item = center.property('exportItem')
    target = tmp_path/'tab.jpg'
    monkeypatch.setattr('voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName', lambda *args: (str(target),'JPEG'))
    original = item.property('captureParameters')
    app.exportController.exportScreenshot(item, item, dict(scope='tab',format='jpeg',size='longEdge',longEdge=512,anonymous=False,parameters=False,measurements=False))
    wait_until(lambda: not app.exportController.busy)
    assert not app.exportController.isError, app.exportController.message
    result = QImage(str(target))
    assert max(result.width(),result.height()) == 512
    assert item.property('captureParameters') == original
    assert not item.property('capturingPng')
    app.exportController.exportScreenshot(item,item,dict(anonymous=False))
    ws.activeViewport.setSliceIndex((ws.activeViewport.sliceIndex + 1) % ws.activeViewport.sliceCount)
    wait_until(lambda: not app.exportController.busy)
    assert app.exportController.isError
    assert item.property('captureParameters') == original
    assert not item.property('capturingPng')

from test_series_sidebar import sidebar_scene

def test_whole_mpr_tab_capture_has_tab_dimensions(sidebar_scene, monkeypatch, tmp_path):
    from test_dicom_tags import wait_until
    from test_tag_qml import find
    from voxplane.model import TabType
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'MPR capture', TabType.MPR)
    wait_until(lambda: ws.activeLoadState.status == 'ready', timeout=15000)
    center = find(window, 'centerPanel')
    wait_until(lambda: center.property('tabExportItem') is not None)
    item = center.property('tabExportItem')
    target = tmp_path/'tab.png'
    monkeypatch.setattr('voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName', lambda *args: (str(target),'PNG'))
    app.exportController.exportScreenshot(center.property('exportItem'), item, dict(scope='tab',anonymous=False))
    wait_until(lambda: not app.exportController.busy)
    assert not app.exportController.isError, app.exportController.message
    image=QImage(str(target))
    assert image.width()/image.height() == pytest.approx(item.width()/item.height(), rel=.01)
    assert not warnings, warnings

def test_nested_capture_flags_restore_original_values(qt_app):
    from PySide6.QtQml import QQmlEngine, QQmlComponent
    from PySide6.QtCore import QUrl
    from voxplane.ui.controller.export_controller import ExportController
    from types import SimpleNamespace
    engine=QQmlEngine(); component=QQmlComponent(engine)
    component.setData(b'import QtQuick; Item { id: root; property bool anonymousExport: false; property bool capturingPng: false; Item { objectName: "child"; property bool anonymousExport: root.anonymousExport; property bool capturingPng: root.capturingPng } }',QUrl())
    item=component.create()
    controller=ExportController(SimpleNamespace(activeViewport=None),None)
    controller._prepare_capture(item)
    assert item.property('capturingPng')
    assert item.childItems()[0].property('capturingPng')
    controller._restore_capture()
    assert not item.property('capturingPng')
    assert not item.childItems()[0].property('capturingPng')
    assert not item.childItems()[0].property('anonymousExport')
    controller.shutdown()
    item.deleteLater()


import os
from test_pacs_qml import scene
from test_pet_fusion import paired_series


def _rgb_pixels(image):
    import numpy as np
    # constBits() does not retain its QImage. Copy while the converted
    # image is alive, before the caller can release the temporary buffer.
    rgb = image.convertToFormat(QImage.Format_RGB888)
    rows = np.frombuffer(rgb.constBits(), dtype=np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
    return rows[:, :rgb.width()*3].reshape(rgb.height(), rgb.width(), 3).astype(float)


def test_capture_rgb_comparison_owns_odd_stride_pixels():
    from PySide6.QtGui import QColor
    image = QImage(17, 23, QImage.Format_RGB888)
    image.fill(QColor(56, 107, 251))
    assert image.bytesPerLine() > image.width() * 3
    pixels = _rgb_pixels(image)
    assert pixels.flags.owndata
    assert pixels.shape == (23, 17, 3)
    assert pixels[22, 16].tolist() == [56, 107, 251]


def _check_preview_notice(rgb, overlay):
    """Compare both lines of the VTK legend with the pixels in the saved image."""
    import numpy as np
    from vtkmodules.util.numpy_support import vtk_to_numpy

    assert overlay.actor.GetVisibility()
    label = overlay.mapper.GetInput()
    width, height, _ = label.GetDimensions()
    x, bottom = map(round, overlay.actor.GetPosition())
    y = rgb.shape[0] - bottom - height
    expected = vtk_to_numpy(label.GetPointData().GetScalars()).reshape(height, width, 4)[::-1, :, :3]
    actual = rgb[y:y+height, x:x+width]
    assert actual.shape == expected.shape
    # A dark blank rectangle must not pass, even if most of its pixels match.
    for line in np.array_split(expected, 2):
        assert np.count_nonzero(line[:, :, 0] > 150) > 20
    np.testing.assert_allclose(actual, expected, atol=3)


@pytest.mark.skipif(os.environ.get('VOXPLANE_NATIVE_QA') != '1', reason='Requires a native desktop OpenGL window')
@pytest.mark.parametrize("preview,lossy", [(False, False), (True, False), (False, True), (True, True)],
                         ids=["full", "preview", "history", "preview-history"])
def test_native_3d_whole_tab_composes_frame_and_restores_flags(scene, paired_series, tmp_path, monkeypatch,
                                                             preview, lossy):
    import numpy as np
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from test_dicom_tags import wait_until
    from test_tag_qml import find
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.ui.volume_render_backend import VolumeRenderBackend

    if preview:
        # A driver can advertise a large per-axis limit but refuse the full allocation.
        accepts = VolumeRenderBackend._can_allocate_texture
        monkeypatch.setattr(VolumeRenderBackend, "_can_allocate_texture",
                            lambda self, shape: max(shape) <= 3 and accepts(self, shape))

    window, app, warnings = scene
    catalog, ct, pet = paired_series
    if lossy:
        import pydicom
        path = ct.instances[-1].path
        ds = pydicom.dcmread(path)
        ds.LossyImageCompression = "01"
        ds.save_as(path, enforce_file_format=True)
    app.panelController.acceptPacsImport(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet]))
    workspace = app.workspaceController
    wait_until(lambda: workspace.activeLoadState.status == 'ready', timeout=20000)
    QTest.qWait(100)
    workspace.createTab(ct.series_instance_uid, 'Native capture', '3d')
    wait_until(lambda: workspace.activeLoadState.status == 'ready', timeout=20000)
    assert workspace.activeTabType == '3d'
    view = workspace.activeViewport
    wait_until(lambda: view._host is not None and view._host.isVisible()
               and view._host.frame_ready and view._host.surface_ready(), timeout=20000)
    backend = view._host.backend
    source = view.volume.modality_pixels.copy()
    assert source.shape == (3, 4, 4)
    if preview:
        assert backend._preview_grids == (("", source.shape, (3, 3, 3)),)
    else:
        assert not backend._preview_grids
    center = find(window, 'centerPanel')
    item = center.property('tabExportItem')
    container = find(window, 'volumeWindowContainer')
    frame = find(window, 'volumeViewportFrame')
    QTest.qWait(100)
    draws = []
    native = view._host.backend.window
    observer = native.AddObserver("StartEvent", lambda *_: draws.append(True))
    try:
        original = view.snapshot_image()
        assert not original.isNull()
        # The explicit render already applied any pending camera/display changes.
        assert len(draws) == 1
    finally:
        native.RemoveObserver(observer)
    origin = container.mapToItem(item, QPointF())
    before = (frame.property('capturingPng'), frame.opacity())
    path = tmp_path/'native-whole-tab.png'
    monkeypatch.setattr('voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName',
                        lambda *args: (str(path), 'PNG'))
    app.exportController.exportScreenshot(center.property('exportItem'), item, dict(scope='tab', anonymous=True))
    wait_until(lambda: not app.exportController.busy, timeout=20000)
    assert not app.exportController.isError, app.exportController.message
    exported = QImage(str(path))
    dpr = window.devicePixelRatio()
    assert exported.width() == pytest.approx(item.width()*dpr, abs=1)
    assert exported.height() == pytest.approx(item.height()*dpr, abs=1)
    bounds = (round(origin.x()*dpr), round(origin.y()*dpr),
              round(container.width()*dpr), round(container.height()*dpr))
    actual = exported.copy(*bounds)
    expected = original.scaled(actual.size(), Qt.IgnoreAspectRatio, Qt.FastTransformation)
    expected_pixels = _rgb_pixels(expected)[2:-2,2:-2]
    assert expected_pixels.std() > 5, 'Native fixture must contain visible rendered content'
    assert np.abs(_rgb_pixels(actual)[2:-2,2:-2]-expected_pixels).mean() < 2
    assert (frame.property('capturingPng'), frame.opacity()) == before
    assert view.snapshot_image() == original
    assert not exported.textKeys()
    assert not warnings, warnings
    source_pixels = _rgb_pixels(original)
    if preview or lossy:
        _check_preview_notice(source_pixels, backend._preview_overlay)
        _check_preview_notice(_rgb_pixels(actual), backend._preview_overlay)
    for scope in ('viewport', 'tab'):
        hidden_path = tmp_path / ('native-no-directions-' + scope + '.png')
        monkeypatch.setattr('voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName',
                            lambda *args: (str(hidden_path), 'PNG'))
        app.exportController.exportScreenshot(center.property('exportItem'), item,
                                              dict(scope=scope, anonymous=True, directions=False))
        wait_until(lambda: not app.exportController.busy, timeout=20000)
        assert not app.exportController.isError, app.exportController.message
        hidden = QImage(str(hidden_path))
        hidden_native = hidden.copy(*bounds) if scope == 'tab' else hidden
        hidden_pixels = _rgb_pixels(hidden_native)
        assert hidden_pixels.shape == source_pixels.shape
        if preview or lossy:
            _check_preview_notice(hidden_pixels, backend._preview_overlay)
        height, width = hidden_pixels.shape[:2]
        assert np.abs(hidden_pixels[:height//3, 2*width//3:] - source_pixels[:height//3, 2*width//3:]).mean() > 1
        assert np.abs(hidden_pixels[height//3:2*height//3, width//3:2*width//3] - source_pixels[height//3:2*height//3, width//3:2*width//3]).mean() < 1
        assert view._host.backend.marker.GetEnabled()
        assert view.snapshot_image() == original
        assert (frame.property('capturingPng'), frame.opacity()) == before

    render = backend.render
    calls = []
    def fail_once(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError('Synthetic capture render failure')
        return render(*args, **kwargs)
    monkeypatch.setattr(backend, 'render', fail_once)
    with pytest.raises(RuntimeError, match='Synthetic capture'):
        view.snapshot_image(directions=False)
    assert backend.marker.GetEnabled()
    assert view.snapshot_image() == original
    backend.marker.SetEnabled(False)
    try:
        hidden_before = view.snapshot_image()
        assert view.snapshot_image(directions=False) == hidden_before
        assert not backend.marker.GetEnabled()
        assert view.snapshot_image() == hidden_before
    finally:
        backend.marker.SetEnabled(True)
        backend.marker.InteractiveOff()
        render(view.state, False, view.display_state, view.visible_mask)
    assert view.snapshot_image() == original
    np.testing.assert_array_equal(view.volume.modality_pixels, source)
    print('Native screenshot evidence:', path)


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires a native desktop OpenGL window")
def test_native_preview_cannot_follow_a_camera_change_during_source_check(scene, paired_series, tmp_path, monkeypatch):
    from threading import Event
    from test_dicom_tags import wait_until
    from test_tag_qml import find
    from voxplane.model import DicomFolderScanSnapshot

    window, app, warnings = scene
    _, ct, pet = paired_series
    ws, export = app.workspaceController, app.exportController
    app.panelController.acceptPacsImport(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet]))
    wait_until(lambda: ws.activeLoadState.status == "ready", timeout=20000)
    ws.createTab(ct.series_instance_uid, "Camera", "3d")
    view = ws.activeViewport
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=30000)
    before = view.snapshot_image()
    center = find(window, "centerPanel")
    item = center.property("exportItem")
    entered, release = Event(), Event()

    def delayed_check(_):
        entered.set()
        assert release.wait(10)

    with monkeypatch.context() as patch:
        patch.setattr("voxplane.core.dicom_anonymizer.check_pixel_identity", delayed_check)
        try:
            export.previewScreenshot(item, center.property("tabExportItem"), dict(anonymous=True))
            wait_until(entered.is_set)
            view.setViewFace("L")
            assert view.snapshot_image() != before
        finally:
            release.set()
        wait_until(lambda: not export.busy)
    assert export.isError and not export.screenshotPreview.ready
    assert not export.screenshotPreview.source and export.canExportPng
    export.previewScreenshot(item, center.property("tabExportItem"), dict(anonymous=True))
    wait_until(lambda: not export.busy)
    assert export.screenshotPreview.ready and not export.isError
    assert not warnings


def test_integer_fields_accept_qml_whole_numbers_only():
    from voxplane.settings.screenshot_presets import validate_options
    values=validate_options({'longEdge':4096.0,'jpegQuality':90.0})
    assert type(values['longEdge']) is int and values['longEdge']==4096
    assert type(values['jpegQuality']) is int and values['jpegQuality']==90
    for value in [True,4096.5,float('inf'),float('nan'),'4096']:
        with pytest.raises(ValueError):validate_options({'longEdge':value})
