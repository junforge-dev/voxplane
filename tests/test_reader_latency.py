"""Priority, cancellation and identity of stack requests."""
from threading import Event

from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_pet_fusion import paired_series
from test_series_sidebar import sidebar_scene
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest
from voxplane.service.render_serivce import RenderService


def test_speculative_read_does_not_delay_or_publish_a_frame(qt_app, paired_series, monkeypatch):
    catalog, ct, _ = paired_series
    service = RenderService(catalog, VolumeManager())
    start, release = Event(), Event()
    reads, completed = [], []
    service.rendered.connect(completed.append)

    def held(path):
        reads.append(path)
        start.set()
        release.wait(5)

    def request(key, index):
        service.submit(StackRenderRequest(request_id=key, viewport_id="test",
                                         series_uid=ct.series_instance_uid, slice_index=index,
                                         window=None, inverted=False))
        wait_until(lambda: completed and completed[-1].response_id == key)
        assert completed[-1].frame_meta.slice_index == index

    try:
        monkeypatch.setattr(service._read_ahead, "_warm", held)
        request("first", 0)
        assert not reads
        request("next", 1)
        wait_until(start.is_set)
        assert reads == [ct.instances[2].path]
        # Reversing must take precedence immediately, even if a remote file
        # blocks the speculative job. A burst must never build a second queue.
        request("reverse", 0)
        request("again", 1)
        service.cancel(["test"])
        release.set()
        service._read_ahead.waitForDone()
        assert reads == [ct.instances[2].path]
        assert len(completed) == 4
        request("restart", 2)
        request("back", 1)
        service._read_ahead.waitForDone()
        assert reads[-1] == ct.instances[0].path
    finally:
        release.set()
        service.shutdown()


def test_toolbar_does_not_rebuild_all_shortcut_bindings_per_button(sidebar_scene, monkeypatch):
    from test_tag_qml import find
    from voxplane.ui.controller import settings_controller

    window, app, records, warnings = sidebar_scene
    settings = app.settingsController
    reads = []
    section = settings.section
    snapshots = []
    copy = settings_controller.deepcopy

    def counted_copy(obj):
        if obj is settings._data:
            snapshots.append(True)
        return copy(obj)

    def counted(key):
        if key == "shortcuts":
            reads.append(key)
        return section(key)

    monkeypatch.setattr(settings, "section", counted)
    monkeypatch.setattr(settings_controller, "deepcopy", counted_copy)
    app.workspaceController.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: app.workspaceController.activeLoadState.status == "ready")
    assert find(window, "primaryTool-window").isEnabled()
    # Opening a series should not serialize the entire preferences list for
    # each of the normal and compact toolbar delegates.
    assert len(reads) <= 1
    # Canvas bindings may read preferences, individual toolbar items must not.
    assert len(snapshots) < 20
    assert not warnings


def test_compressed_mr_reversal_keeps_pixels_cursor_and_annotations_on_the_same_frame(scene, tmp_path):
    import numpy as np
    from pydicom.uid import RLELossless
    from PySide6.QtCore import QPointF
    from PySide6.QtTest import QTest
    from test_enhanced_mr import enhanced_dataset, save_and_scan
    from test_tag_qml import descendants, find
    from test_workspace_persistence import draw_length

    window, app, warnings = scene
    window.resize(1280, 800)
    ds = enhanced_dataset()
    ds.Rows = ds.Columns = 64
    planes = []
    for n, group in enumerate(ds.PerFrameFunctionalGroupsSequence):
        transform = group.PixelValueTransformationSequence[0]
        transform.RescaleSlope, transform.RescaleIntercept = 1, 0
        voi = group.FrameVOILUTSequence[0]
        voi.WindowCenter, voi.WindowWidth = 128, 256
        planes.append(np.full((64, 64), 30 + 16*n, dtype=np.int16))
    ds.PixelData = np.stack(planes).tobytes()
    ds.compress(RLELossless, generate_instance_uid=False)
    _, snapshot = save_and_scan(tmp_path, ds)
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    # Each stack uses a distinct echo / phase of the same SOP instance.
    records = {r.series_instance_uid: r for r in snapshot.series}
    app.workspaceController.createMultiCompareTab(list(records))
    tab = app.workspaceController.activeTab
    views = list(tab.viewports_by_id.values())
    assert len(views) == 4 and tab.scrollMode == 'spatial'
    wait_until(lambda: all(v.loadState == 'ready' for v in views))
    canvases = [find(window, 'imageViewport-' + v.viewportId) for v in views]
    tab.setSliceIndex(0)
    wait_until(lambda: all(not v.render_pending and v._frame_meta.slice_index == 0 for v in views))
    draw_length(views[0])
    for sequence in [(1, 2, 1), (2, 1, 0, 2), (1, 2, 1, 0)]:
        for v in views:
            v.updateCursorPosition(1, 1, 32, 32, 32, 32, True, 0, 0)
        for index in sequence:
            tab.setSliceIndex(index)
        target = sequence[-1]
        wait_until(lambda: all(not v.render_pending and v._frame_meta.slice_index == target for v in views))
        QTest.qWait(50)
        assert tab.sliceIndex == target
        image = window.grabWindow()
        for pos, (v, canvas) in enumerate(zip(views, canvases)):
            record = records[v.viewport_config.series_uid]
            index = record.instances[target].frame_index
            assert v.sliceIndex == target
            assert v._frame_meta.instance_meta.frame_index == index
            assert len(v.measurementController.visible_measurements) == int(pos == 0 and target == 0)
            expected = int(planes[index][32, 32])
            assert v._modality_pixel[32, 32] == expected
            assert float(v.cursorController.cursorInfo['value']) == expected
            shader = next(i for i in descendants(canvas) if i.objectName() == 'scalarDisplayShader')
            middle = shader.mapToScene(QPointF(shader.width() * .5, shader.height() * .5))
            rgb = image.pixelColor((middle * image.devicePixelRatio()).toPoint()).getRgb()[:3]
            assert max(abs(channel - expected) for channel in rgb) <= 2, (pos, index, expected, rgb)
    assert not warnings, warnings
