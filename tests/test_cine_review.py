"""Ordinary cine playback only advances on an approved, visible frame."""
from io import BytesIO
from threading import Event

import numpy as np
from PIL import Image
from pydicom import uid
from pydicom.encaps import generate_frames
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from basic_images import open_images
from test_dicom_tags import qt_app, wait_until
from test_multiframe_review import center, clip, committed, select
from test_pacs_qml import scene
from test_static_ultrasound import copy_fixture
from test_tag_qml import click, find
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker


def test_jpeg_ybr_source_order_and_every_displayed_frame(qt_app, tmp_path):
    ds, snapshot = copy_fixture("examples_ybr_color", tmp_path / "in")
    series, = snapshot.series
    samples = []
    for jpeg in generate_frames(ds.PixelData, number_of_frames=30):
        with Image.open(BytesIO(jpeg)) as pil:
            samples.append(np.asarray(pil.convert("RGB")))
    assert len(series.instances) == len(samples) == 30
    assert len({sample.tobytes() for sample in samples}) == 28
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    worker = DicomRenderWorker(catalog, VolumeManager())
    output, errors = [], []
    worker.render_finished.connect(output.append, Qt.DirectConnection)
    worker.render_failed.connect(errors.append, Qt.DirectConnection)
    for n in (*range(30), *reversed(range(30)), 0, 29, 4):
        worker.handleRenderRequest(StackRenderRequest(request_id="r", viewport_id="v", series_uid=ds.SeriesInstanceUID,
                                                    slice_index=n, window=None, inverted=False))
        assert not errors
        result = output.pop()
        assert result.frame_meta.instance_meta.frame_index == n
        np.testing.assert_array_equal(result.image, samples[n])


def variable():
    ds = clip((22, 62, 102, 240))
    ds.FrameIncrementPointer, ds.FrameTimeVector = 0x00181065, [0, 25, 60, 15]
    ds.RecommendedDisplayFrameRate = 22
    return ds


class Clock:
    now = 10.
    def __call__(self):
        return self.now


def test_variable_intervals_are_source_relative_and_never_cross_clips(scene, tmp_path):
    window, app, warnings = scene
    first = variable()
    second = clip((44, 177, 200), parent=first, interval=120)
    view = open_images(app, tmp_path / "in", first, second)
    tab = app.workspaceController.activeTab
    clock = Clock()
    player = tab.cine
    player.clock = clock
    assert player.info["source"] == "FrameTimeVector" and player.info["recommended"] == 22
    assert player.info["timed"] and player.info["timeMs"] == 0
    tab.setPlaying(True)
    for index, ms, gray in [(1, 25, 62), (2, 85, 102), (3, 100, 240)]:
        wait_until(lambda: player.staged)
        clock.now = 10 + (ms - 2) / 1000
        player.tick()
        assert tab.playing and view.sliceIndex == index - 1
        clock.now = 10 + ms / 1000
        player.tick()
        wait_until(lambda: view.sliceIndex == index and center(window, view) == (gray,) * 3)
        assert player.info["timeMs"] == ms and player.info["number"] == 1
    wait_until(lambda: not tab.playing)
    assert player.info["measuredFps"] == pytest.approx(30)
    assert committed(view, 3)
    select(view, 4)
    assert player.info["number"] == 2 and player.info["intervalMs"] == 120
    assert player.info["source"] == "FrameTime"
    tab.setFps(6)
    assert not player.info["timed"] and player.info["intervalMs"] == pytest.approx(1000 / 6)
    player.useSource(True)
    assert player.info["timed"] and player.info["intervalMs"] == 120
    assert not warnings, warnings


def test_cine_swaps_each_visible_level_before_the_next_publication(scene, tmp_path):
    """Read rendered pixels separately from the uninstrumented playback timing."""
    from PySide6.QtCore import QObject, Slot

    window, app, warnings = scene
    levels = (21, 178, 42, 203, 54, 147, 63, 191)
    view = open_images(app, tmp_path / "in", clip(levels, interval=100))
    tab = app.workspaceController.activeTab
    wait_until(lambda: view.cine_window is window and committed(view, 0))
    assert center(window, view) == (levels[0],) * 3
    seen = []

    class SurfaceObserver(QObject):
        def __init__(self):
            super().__init__()
            self.armed = False
            self.synced = False
            window.afterSynchronizing.connect(self.synced_scene, Qt.QueuedConnection)
            window.frameSwapped.connect(self.new_frame, Qt.QueuedConnection)
            view.imageSourceChanged.connect(self.published)

        @Slot()
        def published(self):
            self.armed = True
            self.synced = False

        @Slot()
        def synced_scene(self):
            self.synced = self.armed

        @Slot()
        def new_frame(self):
            if not self.synced or not self.armed:
                return
            self.armed = self.synced = False
            seen.append((view.sliceIndex, view._frame_meta.instance_meta.frame_index, center(window, view)))

    observer = SurfaceObserver()
    try:
        tab.setPlaying(True)
        wait_until(lambda: not tab.playing and len(seen) == len(levels) - 1, timeout=10000)
    finally:
        window.afterSynchronizing.disconnect(observer.synced_scene)
        window.frameSwapped.disconnect(observer.new_frame)
        view.imageSourceChanged.disconnect(observer.published)
    assert seen == [(i, i, (value,) * 3) for i, value in enumerate(levels) if i]
    assert not warnings, warnings


def test_queued_and_inflight_swaps_cannot_present_a_later_image(scene, tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal

    class Surface(QObject):
        afterSynchronizing = Signal()
        frameSwapped = Signal()

        def isVisible(self):
            return True

        def update(self):
            pass

    def flush():
        QCoreApplication.sendPostedEvents(None, QEvent.MetaCall)

    window, app, warnings = scene
    view = open_images(app, tmp_path / "in", clip((21, 168), interval=100))
    tab = app.workspaceController.activeTab
    surface = Surface()
    view.attachCineWindow(surface)
    clock = Clock()
    tab.cine.clock = clock
    tab.setPlaying(True)
    wait_until(lambda: tab.cine.staged)
    # These events already belong to an older scene, but the GUI thread
    # will only see their queued callbacks after the image has changed.
    surface.afterSynchronizing.emit()
    surface.frameSwapped.emit()
    clock.now += .1
    tab.cine._source_checked(tab.cine._pending, None)
    assert view.sliceIndex == 1
    flush()
    assert tab.playing
    # A previous frame can also finish rendering after the new publication.
    surface.frameSwapped.emit()
    flush()
    assert tab.playing
    surface.afterSynchronizing.emit()
    flush()
    assert tab.playing
    surface.frameSwapped.emit()
    flush()
    assert not tab.playing
    assert center(window, view) == (168,) * 3
    assert not warnings, warnings


def test_cine_does_not_accumulate_presentation_latency_or_rush_after_a_stall(scene, tmp_path):
    window, app, warnings = scene
    levels = (21, 50, 78, 120, 168, 204)
    view = open_images(app, tmp_path / "in", clip(levels, interval=40))
    tab = app.workspaceController.activeTab
    clock = Clock()
    tab.cine.clock = clock
    presented = []

    def presentation():
        presented.append(view.sliceIndex)
        # Include the time until the window swaps, after the source was checked.
        clock.now += .500 if view.sliceIndex == 3 else .019

    view.imageSourceChanged.connect(presentation)
    tab.setPlaying(True)
    for index, ms in enumerate((40, 80, 120, 660, 700), 1):
        wait_until(lambda: tab.cine.staged)
        clock.now = 10 + (ms - 1) / 1000
        tab.cine.tick()
        assert not tab.cine._checking and view.sliceIndex == index - 1
        clock.now = 10 + ms / 1000
        tab.cine.tick()
        wait_until(lambda: view.sliceIndex == index and view._frame_meta.slice_index == index)
        assert center(window, view) == (levels[index],) * 3
    wait_until(lambda: not tab.playing)
    assert presented == [1, 2, 3, 4, 5]
    assert not warnings, warnings


def test_missing_pointer_ui_manual_speed_and_workspace(scene, tmp_path):
    window, app, warnings = scene
    first = variable()
    manual = clip((31, 43, 115), parent=first, interval=None)
    manual.RecommendedDisplayFrameRate = 28
    view = open_images(app, tmp_path / "in", first, manual)
    ws = app.workspaceController
    select(view, 5)
    tab = ws.activeTab
    tab.toolController.activateTool("play")
    assert not tab.cine.info["timed"] and tab.cine.info["timeMs"] is None
    assert tab.cine.info["recommended"] == 28
    assert "手动" in find(window, "cineTiming").property("text")
    assert "28" in find(window, "cineHint").property("text")
    tab.setFps(24)
    assert tab.fps == 24
    manager = app.workspaceDocumentController
    doc = tmp_path / "saved.voxworkspace"
    assert manager.save_to(doc)
    wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    assert manager.restore_from(doc)
    wait_until(lambda: not manager.busy, timeout=20000)
    assert not manager.isError, manager.message
    wait_until(lambda: ws.activeViewport is not None and committed(ws.activeViewport, 5))
    tab = ws.activeTab
    assert tab.fps == 24 and not tab.playing and not tab.cine.info["timed"]
    assert tab.cine.info["number"] == 2 and tab.cine.info["frame"] == 2
    select(ws.activeViewport, 0)
    assert not tab.cine.info["timed"]
    tab.cine.useSource(True)
    assert tab.cine.info["timed"]
    assert not warnings, warnings


@pytest.mark.parametrize("check", ["navigation", "export"])
def test_pending_manual_seek_keeps_displayed_clip_and_never_widens_export(scene, tmp_path, monkeypatch, check):
    window, app, warnings = scene
    first = clip((36, 73, 175), interval=40)
    second = clip((90, 190), parent=first, interval=75)
    view = open_images(app, tmp_path / "in", first, second)
    select(view, 2)
    tab = app.workspaceController.activeTab
    tab.toolController.activateTool("play")
    label = find(window, "cinePosition")
    assert "片段 1/2 · 帧 3/3" in label.property("text")
    entered, release = Event(), Event()
    from voxplane.core.dicom_loader import DicomLoader
    read = DicomLoader.read_frame

    def delayed(self, path, frame_index=None, **kwargs):
        if path.name == "image-1.dcm" and frame_index == 0:
            entered.set()
            assert release.wait(12)
        return read(self, path, frame_index, **kwargs)

    monkeypatch.setattr(DicomLoader, "read_frame", delayed)
    ctrl = app.seriesExportController
    try:
        view.setSliceIndex(3)
        wait_until(entered.is_set)
        QTest.qWait(50)
        if check == "navigation":
            info = tab.cine.info
            assert (info["number"], info["frame"], info["frameCount"], info["timeMs"]) == (1, 3, 3, 80)
            assert "片段 1/2 · 帧 3/3" in label.property("text")
            assert center(window, view) == (175,) * 3
            assert not tab.slicePlaybackAvailable
        else:
            ctrl.openSeries(first.SeriesInstanceUID)
            assert (ctrl.exportScope, ctrl.sourceFileCount, ctrl.selectedFrameCount) == ("", 0, 0)
            assert "重新打开" in find(window, "exportSelectionCount").property("text")
            assert not find(window, "startExport").isEnabled()
            assert find(window, "exportScopeSeries").isEnabled()
    finally:
        release.set()
    wait_until(lambda: committed(view, 3))
    if check == "navigation":
        assert "片段 2/2 · 帧 1/2" in label.property("text")
        assert center(window, view) == (90,) * 3
        assert tab.slicePlaybackAvailable
    else:
        assert ctrl.exportScope == "" and ctrl.sourceFileCount == 0
        click(window, find(window, "exportScopeSeries"))
        assert ctrl.exportScope == "series" and ctrl.selectedFrameCount == 5
        click(window, find(window, "exportDialogClose"))
        wait_until(lambda: not ctrl.dialogOpen)
        ctrl.openSeries(first.SeriesInstanceUID)
        assert ctrl.exportScope == "frame" and ctrl.selectedFrameCount == 1
        assert ctrl._sources[0].selected == (0,) and ctrl._sources[0].instance.path.name == "image-1.dcm"
        assert ctrl.selectionPosition == "片段 2/2 · 帧 1/2"
        assert find(window, "exportFormat").property("currentIndex") == 1
    assert not warnings, warnings


@pytest.mark.parametrize("action", ["pause", "seek", "tab", "close", "export"])
def test_pending_cine_does_not_replace_paused_pixels(scene, tmp_path, action, monkeypatch):
    window, app, warnings = scene
    ds = clip((36, 73, 175, 240), interval=20)
    view = open_images(app, tmp_path / "in", ds)
    ws = app.workspaceController
    tab = ws.activeTab
    original = tab.tab_config.tab_id
    text = view.textAnnotationController
    text.setAnnotationText("First")
    text.addAnnotation(10, 6, 96, 44)
    wait_until(lambda: center(window, view) == (36,) * 3)
    enter, release, decoded, cancelled = Event(), Event(), Event(), Event()
    from voxplane.core.dicom_loader import DicomLoader
    read = DicomLoader.read_frame
    def delayed(self, path, frame_index=None, **kwargs):
        if frame_index == 1:
            enter.set()
            assert release.wait(10)
        try:
            result = read(self, path, frame_index, **kwargs)
        except InterruptedError:
            if frame_index == 1:
                cancelled.set()
            raise
        if frame_index == 1:
            decoded.set()
        return result
    monkeypatch.setattr(DicomLoader, "read_frame", delayed)
    viewport_id = view.viewportId
    delivered = []
    app.render_service.rendered.connect(lambda result: delivered.append(result.viewport_id))
    try:
        tab.setPlaying(True)
        wait_until(enter.is_set)
        QTest.qWait(90)
        assert view.sliceIndex == 0 and len(text.annotationItems) == 1
        assert not app.exportController.canExportPng and tab.playing
        if action == "pause":
            tab.pausePlayback()
        elif action == "export":
            export = app.seriesExportController
            export.openSeries(ds.SeriesInstanceUID)
            assert export.exportScope == "frame" and export._sources[0].selected == (0,)
            click(window, find(window, "exportDialogClose"))
            wait_until(lambda: not export.dialogOpen)
        elif action == "seek":
            for index in [3, 2, 0, 3, 2]:
                view.setSliceIndex(index)
        elif action == "tab":
            ws.createTab(ds.SeriesInstanceUID, "Tags", "tag")
            wait_until(lambda: ws.activeTabType == "tag")
        else:
            ws.closeTab(original)
        if action != "close":
            assert not tab.playing
    finally:
        release.set()
    # Closing cancels the worker. A cooperative decoder may stop before
    # producing pixels, while an older one may finish the in-flight read.
    wait_until(lambda: decoded.is_set() or (action == "close" and cancelled.is_set()))
    QTest.qWait(60)
    if action == "close":
        assert not ws.tabs and viewport_id not in delivered
    else:
        if action == "tab":
            ws.activateTabId(original)
        expected = 2 if action == "seek" else 0
        wait_until(lambda: committed(view, expected))
        wait_until(lambda: center(window, view) == ((175 if expected else 36),) * 3)
        assert len(text.annotationItems) == (0 if expected else 1)
        assert app.exportController.canExportPng
        app.seriesExportController.openSeries(ds.SeriesInstanceUID)
        assert app.seriesExportController.exportScope == "frame"
        assert app.seriesExportController._sources[0].selected == (expected,)
    assert not warnings, warnings


def test_actual_playback_ui_and_replay_of_second_clip(scene, tmp_path):
    window, app, warnings = scene
    ds = clip((33, 75), interval=40)
    second = clip((145, 168, 190, 220), parent=ds, interval=80)
    view = open_images(app, tmp_path / "in", ds, second)
    select(view, 2)
    tab = app.workspaceController.activeTab
    tab.toolController.activateTool("play")
    player = tab.cine
    assert player.info["timed"] and player.info["number"] == 2
    seen = []
    view.imageSourceChanged.connect(lambda: seen.append(view.sliceIndex))
    for expected in ([3, 4, 5], [2, 3, 4, 5]):
        seen.clear()
        click(window, find(window, "phasePlaybackButton"))
        wait_until(lambda: not tab.playing and committed(view, 5), timeout=6000)
        assert seen == expected
        assert center(window, view) == (220,) * 3
        assert 0 < player.info["measuredFps"] < 22
    assert "FPS" in find(window, "cineActualRate").property("text")
    assert not warnings, warnings


def test_montage_uses_each_clip_window_until_manual_adjustment_and_on_double_click(scene, tmp_path):
    from PySide6.QtCore import QPointF
    from voxplane.model import ToolType
    window, app, warnings = scene
    first = clip((30, 65, 120))
    second = clip((25700, 51400), bits=16, parent=first)
    stack = open_images(app, tmp_path / "in", first, second)
    stack.applyWindowPreset(70, 100)
    panel, ws = app.panelController, app.workspaceController
    panel.openSeriesView(first.SeriesInstanceUID, "montage")
    wait_until(lambda: ws.activeTabType == "montage" and ws.activeLoadState.status == "ready")
    montage = ws.activeViewport
    tile = find(window, "montageSliceImage-3")

    def point():
        return tile.mapToScene(QPointF(tile.width()/2, tile.height()/2))

    def check(level):
        wait_until(lambda: montage._active_request is None and len(montage._display_frames) == 5)
        QTest.qWait(90)
        shot = window.grabWindow()
        assert shot.pixelColor((point() * shot.devicePixelRatio()).toPoint()).red() == level

    check(100)
    summary = find(window, "montageSourceSummary")
    assert "2 段 · 5 帧" in summary.property("text") and "WW" not in summary.property("text")
    assert montage.supportsGrayscaleWindow and not montage.supportsCtWindow
    montage.toggleInverted()
    assert montage.inverted
    check(155)
    montage.applyWindowPreset(128, 256)
    check(0)
    assert "WW 256 / WL 128" in summary.property("text")
    montage.reset_tool_state(ToolType.WINDOW)
    check(100)
    assert "WW" not in summary.property("text")
    QTest.mouseDClick(window, Qt.LeftButton, Qt.NoModifier, point().toPoint())
    wait_until(lambda: ws.activeViewport is stack and committed(stack, 3))
    assert stack.windowWidth == 65535
    wait_until(lambda: center(window, stack) == (100,) * 3)
    assert not warnings, warnings


def test_manual_window_persists_inside_a_clip_and_reset_uses_that_clip(scene, tmp_path):
    window, app, warnings = scene
    first = clip((30, 65, 120))
    second = clip((25700, 51400), bits=16, parent=first)
    view = open_images(app, tmp_path / "in", first, second)
    select(view, 3)
    view.applyWindowPreset(500, 1000)
    select(view, 4)
    assert view.windowWidth == 1000
    click(window, find(window, "activeToolReset"))
    wait_until(lambda: committed(view, 4))
    assert view.windowWidth == 65535
    wait_until(lambda: center(window, view) == (200,) * 3)
    select(view, 0)
    assert view.windowWidth == 255
    assert not warnings, warnings


def test_playback_switches_source_windows_and_pixel_tools(scene, tmp_path):
    from basic_images import image
    window, app, warnings = scene
    first = clip((30, 65, 120))
    second = clip((25700, 51400), bits=16, parent=first)
    rgb = np.zeros((2, 64, 128, 3), dtype=np.uint8)
    rgb[0, :, :, 0], rgb[1, :, :, 2] = 220, 210
    color = image(uid.UltrasoundMultiFrameImageStorage, "US", rgb, frames=True)
    color.InstanceNumber = 3
    color.StudyInstanceUID, color.SeriesInstanceUID = first.StudyInstanceUID, first.SeriesInstanceUID
    view = open_images(app, tmp_path / "in", first, second, color)
    tab = app.workspaceController.activeTab
    def window_tool():
        return any(tool["toolType"] == "window" for tool in tab.toolController.tools)
    assert view.supportsGrayscaleWindow and window_tool()
    view.applyWindowPreset(85, 80)
    select(view, 2)
    assert view.windowWidth == 80
    tab.toolController.activateTool("play")
    click(window, find(window, "cineNextClip"))
    wait_until(lambda: committed(view, 3))
    assert view.windowWidth == 65535
    wait_until(lambda: center(window, view) == (100,) * 3)
    click(window, find(window, "cineNextClip"))
    wait_until(lambda: committed(view, 5))
    assert not view.supportsGrayscaleWindow and not window_tool()
    wait_until(lambda: center(window, view) == (220, 0, 0))
    click(window, find(window, "cinePreviousClip"))
    wait_until(lambda: committed(view, 3))
    assert view.supportsGrayscaleWindow and window_tool()
    wait_until(lambda: center(window, view) == (100,) * 3)
    assert not warnings, warnings


def test_pause_discards_a_decoded_but_not_due_frame(scene, tmp_path):
    window, app, warnings = scene
    ds = clip((32, 88, 218), interval=200)
    view = open_images(app, tmp_path / "in", ds)
    tab = app.workspaceController.activeTab
    tab.setPlaying(True)
    wait_until(lambda: tab.cine.staged)
    assert tab.cine._window is window
    tab.pausePlayback()
    QTest.qWait(270)
    assert committed(view, 0) and center(window, view) == (32,) * 3
    assert not tab.cine.timer.isActive() and not tab.cine.staged
    assert not warnings, warnings


@pytest.mark.parametrize("stage", ["216", "217"])
@pytest.mark.parametrize("when", ["before-lookup", "after-decode"])
def test_replaced_clip_never_publishes_a_queued_frame(scene, tmp_path, stage, when):
    from test_projection_cine import projection
    window, app, warnings = scene
    maker = clip if stage == "216" else projection
    ds = maker(levels=(22, 188), interval=250)
    folder = tmp_path / "input"
    view = open_images(app, folder, ds)
    wait_until(lambda: center(window, view) == (22,) * 3)
    tab = app.workspaceController.activeTab
    clock = Clock()
    tab.cine.clock = clock
    seen = []
    view.imageSourceChanged.connect(lambda: seen.append(view.sliceIndex) if view.imageSource else None)
    if when == "after-decode":
        tab.setPlaying(True)
        wait_until(lambda: tab.cine.staged)
    path = folder / "image-0.dcm"
    other = tmp_path / "new.dcm"
    maker(levels=(199, 33), interval=250).save_as(other, enforce_file_format=True)
    other.replace(path)
    if when == "before-lookup":
        tab.setPlaying(True)
    else:
        clock.now += .5
        tab.cine.tick()
    wait_until(lambda: not tab.playing)
    assert not seen and not view.render_pending
    assert view.loadState == "error" and not view.imageSource and view._frame_meta is None
    assert not app.exportController.canExportPng and not warnings, warnings


@pytest.mark.parametrize("action", ["pause", "seek", "close"])
def test_late_source_check_cannot_interrupt_a_new_selection(scene, tmp_path, monkeypatch, action):
    from voxplane.ui.controller.tab import cine_playback
    window, app, warnings = scene
    view = open_images(app, tmp_path, clip((22, 155, 234), interval=30))
    ws = app.workspaceController
    tab = ws.activeTab
    start, release, done = Event(), Event(), Event()

    def delayed_check(_):
        start.set()
        assert release.wait(8)
        done.set()
        raise OSError("obsolete response")

    monkeypatch.setattr(cine_playback, "file_revision", delayed_check)
    try:
        tab.setPlaying(True)
        wait_until(start.is_set)
        if action == "seek":
            select(view, 2)
        elif action == "close":
            ws.closeTab(tab.tab_config.tab_id)
        else:
            tab.pausePlayback()
    finally:
        release.set()
    wait_until(done.is_set)
    QTest.qWait(70)
    if action == "close":
        assert not ws.tabs
    else:
        assert not tab.playing and committed(view, 2 if action == "seek" else 0)
        wait_until(lambda: center(window, view) == ((234 if action == "seek" else 22),) * 3)
    assert not warnings, warnings


def test_failed_lookahead_stops_at_verified_frame_and_next_clip_works(scene, tmp_path, monkeypatch):
    window, app, warnings = scene
    first = clip((25, 75, 125), interval=70)
    second = clip((54, 105), parent=first)
    view = open_images(app, tmp_path / "in", first, second)
    from voxplane.core.dicom_loader import DicomLoader
    read = DicomLoader.read_frame
    def damaged(self, path, frame_index=None, **kwargs):
        if frame_index == 2:
            raise ValueError("Deliberately unreadable frame")
        return read(self, path, frame_index, **kwargs)
    monkeypatch.setattr(DicomLoader, "read_frame", damaged)
    tab = app.workspaceController.activeTab
    tab.setPlaying(True)
    wait_until(lambda: not tab.playing)
    assert committed(view, 1) and center(window, view) == (75,) * 3
    assert tab.cine.info["failedFrame"] == 3
    assert "3" in find(window, "cineError").property("text")
    tab.cine.selectClip(2)
    wait_until(lambda: committed(view, 3) and center(window, view) == (54,) * 3)
    assert not tab.cine.info["failedFrame"] and not warnings, warnings
