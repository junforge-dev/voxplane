"""Ordinary cine frames keep a file identity, a source frame and a display position."""
from zipfile import ZipFile

import numpy as np
import pydicom
from pydicom import uid
import pytest
from PySide6.QtCore import Qt, QPointF, QSize
from PySide6.QtGui import QImage

from basic_images import image, open_images, scan
from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import click, descendants, find
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.series_sidebar import build_sidebar_rows
from voxplane.core.series_export import ExportRequest, export_sources, export_series
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest, MontageRenderRequest
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker
from voxplane.qt_export.series_thumbnail import read_series_thumbnail


def clip(levels=(0, 55, 110), *, sop=uid.UltrasoundMultiFrameImageStorage, modality="US",
         parent=None, bits=8, interval=40):
    samples = np.broadcast_to(np.array(levels, dtype="u1" if bits == 8 else "<u2")[:, None, None],
                              (len(levels), 64, 128)).copy()
    ds = image(sop, modality, samples, frames=True)
    if interval:
        ds.FrameTime, ds.FrameIncrementPointer = interval, 0x00181063
    if parent:
        ds.StudyInstanceUID, ds.SeriesInstanceUID = parent.StudyInstanceUID, parent.SeriesInstanceUID
        ds.InstanceNumber = int(parent.InstanceNumber) + 1
    return ds


def center(window, view):
    cell = find(window, "imageViewport-" + view.viewportId)
    layer = next(i for i in descendants(cell) if i.objectName() == "dicomPixelLayer")
    point = layer.mapToScene(QPointF(view.imageColumns / 2, view.imageRows / 2))
    shot = window.grabWindow()
    return shot.pixelColor((point * shot.devicePixelRatio()).toPoint()).getRgb()[:3]


def committed(view, index):
    return (view.loadState == "ready" and not view.render_pending and view.sliceIndex == index
            and view._frame_meta is not None and view._frame_meta.slice_index == index)


def select(view, index):
    view.setSliceIndex(index)
    wait_until(lambda: committed(view, index))


@pytest.mark.parametrize("sop,modality,bits,syntax", [
    (uid.UltrasoundMultiFrameImageStorage, "US", 8, uid.ExplicitVRLittleEndian),
    (uid.UltrasoundMultiFrameImageStorage, "US", 16, uid.RLELossless),
    (uid.UltrasoundMultiFrameImageStorage, "US", 16, uid.DeflatedExplicitVRLittleEndian),
    (uid.MultiFrameGrayscaleByteSecondaryCaptureImageStorage, "CT", 8, uid.RLELossless),
    (uid.MultiFrameGrayscaleWordSecondaryCaptureImageStorage, "OT", 16, uid.ExplicitVRLittleEndian),
])
def test_indexed_gray_render_thumbnail_montage_and_png(tmp_path, qt_app, sop, modality, bits, syntax):
    levels = (0, 55, 110)
    raw = [v * (257 if bits == 16 else 1) for v in levels]
    ds = clip(raw, sop=sop, modality=modality, bits=bits)
    if syntax == uid.RLELossless:
        ds.compress(syntax, encoding_plugin="pydicom")
    else:
        ds.file_meta.TransferSyntaxUID = syntax
    snapshot = scan(tmp_path / "in", ds)
    series, = snapshot.series
    assert [i.frame_index for i in series.instances] == [0, 1, 2]
    assert read_series_thumbnail(series.first_file, 1).pixelColor(32, 15).red() == 55
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    worker = DicomRenderWorker(catalog, VolumeManager())
    output, errors = [], []
    worker.render_finished.connect(output.append, Qt.DirectConnection)
    worker.render_failed.connect(errors.append, Qt.DirectConnection)
    for cls in (StackRenderRequest, MontageRenderRequest):
        for index in (0, 2, 1, 0):
            worker.handleRenderRequest(cls(request_id="r", viewport_id="v", series_uid=ds.SeriesInstanceUID,
                                           slice_index=index, window=None, inverted=False))
            assert not errors
            result = output.pop()
            assert result.frame_meta.instance_meta.frame_index == index
            np.testing.assert_array_equal(result.modality_pixel, raw[index])
            np.testing.assert_array_equal(result.image, levels[index])
    for fmt, selection, expected in (("png", [1], [55]), ("png", [0, 1, 2], levels), ("dicom", [2], levels)):
        sources = export_sources([series.instances[i] for i in selection])
        out = export_series(ExportRequest.from_sources(sources, tmp_path / "export", fmt, False))
        files = sorted(out.directory.iterdir())
        assert out.frame_count == len(expected)
        if fmt == "png":
            assert [QImage(str(file)).pixelColor(7, 4).red() for file in files] == list(expected)
        else:
            file, = files
            assert file.read_bytes() == series.first_file.read_bytes()
            assert list(pydicom.dcmread(file).pixel_array[:, 0, 0]) == raw


def spatial_capture(storage):
    from pydicom.dataset import Dataset

    def item(**fields):
        obj = Dataset()
        for key, value in fields.items():
            setattr(obj, key, value)
        return obj

    levels = [31, 63, 177]
    colors = [(level,) * 3 for level in levels]
    if storage != "US":
        if storage in ("RGB-SC", "RGB-planar"):
            colors = [(level, 255 - level, 95) for level in levels]
            pixels = np.stack([np.full((64, 128, 3), color, dtype="u1") for color in colors])
            ds = image(uid.MultiFrameTrueColorSecondaryCaptureImageStorage, "XC", pixels, frames=True)
            if storage == "RGB-planar":
                ds.PlanarConfiguration = 1
                ds.PixelData = pixels.transpose(0, 3, 1, 2).tobytes()
            ds.FrameIncrementPointer = 0x00182005
            ds.SliceLocationVector = [1, 2, 3]
        else:
            ds = clip(levels, sop=uid.MultiFrameGrayscaleByteSecondaryCaptureImageStorage, interval=None)
            ds.FrameIncrementPointer = 0x52009230
        ds.SharedFunctionalGroupsSequence = [item(
            PixelMeasuresSequence=[item(PixelSpacing=[.4, .2])],
            PlaneOrientationSequence=[item(ImageOrientationPatient=[1, 0, 0, 0, 1, 0])])]
        ds.PerFrameFunctionalGroupsSequence = [item(
            PlanePositionSequence=[item(ImagePositionPatient=[0, 0, 3-i])]) for i in range(3)]
        if storage == "SC":
            for index, group in enumerate(ds.PerFrameFunctionalGroupsSequence):
                group.FrameContentSequence = [item(InStackPositionNumber=index + 1)]
    else:
        ds = clip(levels, interval=None)
        ds.FrameIncrementPointer = 0x00540080
        ds.SliceVector = [3, 2, 1]
    return ds, colors


@pytest.mark.parametrize("storage", ["SC", "RGB-SC", "RGB-planar", "US"])
def test_spatial_frames_keep_original_numbers_without_a_clock_or_3d(scene, tmp_path, storage):
    window, app, warnings = scene
    ds, colors = spatial_capture(storage)
    view = open_images(app, tmp_path / "in", ds)
    tab = app.workspaceController.activeTab
    tab.toolController.activateTool("play")
    wait_until(lambda: find(window, "cineTiming").isVisible())
    assert "空间" in find(window, "cineTiming").property("text")
    assert not tab.cine.info["timed"] and tab.cine.info["timeMs"] is None
    assert not view.showScaleBar and not app.panelController.canOpenSeriesView(ds.SeriesInstanceUID, "mpr")
    for n in (2, 0, 1):
        select(view, n)
        wait_until(lambda: center(window, view) == colors[n])
        assert tab.cine.info["frame"] == n + 1
    series = app._series_catalog.get_series(ds.SeriesInstanceUID)
    if storage != "US":
        thumb = read_series_thumbnail(series.first_file)
        assert thumb.size() == QSize(128, 128)
        assert thumb.pixelColor(64, 64).getRgb()[:3] == colors[0]
    files = export_series(ExportRequest.from_sources(
        export_sources(series.instances), tmp_path / "export", "png", False))
    images = [QImage(str(path)) for path in sorted(files.directory.glob("*.png"))]
    assert [im.pixelColor(7, 4).getRgb()[:3] for im in images] == colors
    assert all(im.size() == QSize(128, 64) for im in images)
    anonymized = export_series(ExportRequest.from_sources(
        export_sources(series.instances), tmp_path / "anonymous", "dicom", True))
    exported, = anonymized.directory.iterdir()
    recovered = pydicom.dcmread(exported)
    assert recovered.SOPInstanceUID != ds.SOPInstanceUID and recovered.PatientName != ds.PatientName
    assert recovered.PixelData == ds.PixelData and recovered.FrameIncrementPointer == ds.FrameIncrementPointer
    if storage in ("RGB-SC", "RGB-planar"):
        assert recovered.SliceLocationVector == ds.SliceLocationVector
        assert recovered.PlanarConfiguration == ds.PlanarConfiguration
    restored, = list(DicomFolderScanner().scan(exported.parent))[-1].series
    assert [i.frame_index for i in restored.instances] == [0, 1, 2]
    assert restored.instances[0].image_facts.planar_rgb_capture == (storage == "RGB-planar")
    assert not warnings, warnings


def mixed_color_captures():
    planar, colors = spatial_capture("RGB-planar")
    normal, _ = spatial_capture("RGB-SC")
    normal.StudyInstanceUID = planar.StudyInstanceUID
    normal.SeriesInstanceUID = planar.SeriesInstanceUID
    normal.InstanceNumber, planar.InstanceNumber = 1, 2
    return normal, planar, colors


def test_planar_capture_notice_follows_file_and_export(scene, tmp_path):
    window, app, warnings = scene
    normal, planar, colors = mixed_color_captures()
    view = open_images(app, tmp_path / "in", normal, planar)
    ws = app.workspaceController
    select(view, 3)
    wait_until(lambda: center(window, view) == colors[0])
    for locale, label in (("zh-CN", "分平面 RGB"), ("en-US", "Planar RGB"), ("pt-BR", "RGB planar")):
        app.languageController.selectLanguage(locale)
        wait_until(lambda: label in find(window, "overlay-topRight").property("text"))
        assert label in app.exportController.pixelNotice
    app.languageController.selectLanguage("zh-CN")
    select(view, 2)
    wait_until(lambda: "分平面 RGB" not in find(window, "overlay-topRight").property("text"))
    select(view, 4)
    ws.activeTab.toolController.activateTool("export")
    assert "分平面 RGB" in find(window, "capturePixelNotice").property("text")
    click(window, find(window, "exportPng"))
    wait_until(lambda: app.exportController.screenshotPreview.ready)
    assert "分平面 RGB" in find(window, "previewPixelNotice").property("text")
    assert not warnings, warnings


def test_planar_capture_notice_is_per_montage_tile(scene, tmp_path):
    window, app, warnings = scene
    normal, planar, _ = mixed_color_captures()
    open_images(app, tmp_path / "in", normal, planar)
    ws = app.workspaceController
    app.panelController.openSeriesView(normal.SeriesInstanceUID, "montage")
    wait_until(lambda: ws.activeTabType == "montage" and ws.activeLoadState.status == "ready")
    wait_until(lambda: len(ws.activeViewport._display_frames) == 6)
    notices = [t for t in descendants(window.contentItem())
               if t.objectName().startswith("montageProjectionNotice-") and t.isVisible()]
    assert {t.objectName() for t in notices} == {f"montageProjectionNotice-{i}" for i in (3, 4, 5)}
    assert all("分平面 RGB" in t.property("text") for t in notices)
    assert not warnings, warnings


def test_planar_capture_export_scope_and_per_file_preview(scene, tmp_path):
    window, app, warnings = scene
    normal, planar, _ = mixed_color_captures()
    view = open_images(app, tmp_path / "in", normal, planar)
    select(view, 0)
    controller = app.seriesExportController
    controller.openSeries(normal.SeriesInstanceUID)
    assert controller.exportScope == "frame"
    assert "分平面 RGB" not in find(window, "exportPixelNotice").property("text")
    click(window, find(window, "exportScopeSeries"))
    assert "分平面 RGB" in find(window, "exportPixelNotice").property("text")
    find(window, "exportFormat").setProperty("currentIndex", 0)
    click(window, find(window, "reviewExportFrames"))
    frame = find(window, "exportPreviewImage")
    wait_until(lambda: frame.property("ready"))
    assert not controller.previewProjectionNotice
    position = find(window, "exportPreviewSource")
    for step, clip_number, frame_number in (("Next", 1, 2), ("Next", 1, 3), ("Next", 2, 1), ("Previous", 1, 3)):
        click(window, find(window, "exportPreview" + step))
        expected = f"片段 {clip_number}/2 · 帧 {frame_number}/3"
        wait_until(lambda: frame.property("ready") and expected in position.property("text"))
        if clip_number == 2:
            assert "分平面 RGB" in find(window, "exportProjectionNotice").property("text")
        else:
            assert not controller.previewProjectionNotice
    assert abs(frame.property("paintedWidth") - frame.property("paintedHeight")) < 2
    assert not warnings, warnings


@pytest.mark.parametrize("deflated", [False, True])
def test_two_clips_counts_and_current_source_frame(scene, tmp_path, deflated):
    window, app, warnings = scene
    first = clip()
    second = clip((20, 155), parent=first)
    if deflated:
        second.file_meta.TransferSyntaxUID = uid.DeflatedExplicitVRLittleEndian
    view = open_images(app, tmp_path / "in", second, first)
    catalog = app._series_catalog
    series = catalog.get_series(first.SeriesInstanceUID)
    row = build_sidebar_rows([series], "", set(), {})[-1]
    assert row["dicomFileCount"] == 2 and row["frameCount"] == 5
    assert "2 段" in row["countLabel"] and "5 帧" in row["countLabel"]
    wait_until(lambda: first.SeriesInstanceUID in app.panelController._thumbnails)
    thumb = app.panelController._image_provider.requestImage("thumbnail-" + first.SeriesInstanceUID, QSize(), QSize())
    assert thumb.pixelColor(12, 16).red() == 55  # middle frame of the first clip
    for index, number, frame, level in ((4, 2, 2, 155), (0, 1, 1, 0), (2, 1, 3, 110), (3, 2, 1, 20)):
        select(view, index)
        wait_until(lambda: center(window, view) == (level,) * 3)
        info = view.overlayInfo
        assert (info["clipNumber"], info["sourceFrameNumber"]) == (number, frame)
        assert info["clipCount"] == 2 and info["sourceFrameCount"] == (3 if number == 1 else 2)
        assert "Frame: " + str(frame) in find(window, "overlay-topLeft").property("text")
    c = app.seriesExportController
    c.openSeries(first.SeriesInstanceUID)
    assert (c.exportScope, c.sourceFileCount, c.sourceFrameCount, c.selectedFrameCount) == ("frame", 1, 2, 1)
    click(window, find(window, "exportScopeSeries"))
    assert (c.sourceFileCount, c.sourceFrameCount, c.selectedFrameCount) == (2, 5, 5)
    assert not warnings, warnings


def test_same_pixels_different_frames_and_open_workspace_after_append(scene, tmp_path):
    window, app, warnings = scene
    main = clip((60, 60, 60))
    extra = clip((60, 60), parent=main)
    panel, ws = app.panelController, app.workspaceController
    initial, additional = tmp_path / "first.dcm", tmp_path / "second.dcm"
    main.save_as(initial, enforce_file_format=True)
    extra.save_as(additional, enforce_file_format=True)
    archive = tmp_path / "clip.zip"
    with ZipFile(archive, "w") as z:
        z.write(additional, "clip.dcm")
    for path, count in ((initial, 3), (archive, 5), (initial, 5), (additional, 5)):
        assert panel._start_import([str(path)])
        wait_until(lambda: not panel.scanning, timeout=10000)
        record = app._series_catalog.get_series(main.SeriesInstanceUID)
        assert len(record.instances) == count
        if count == 3:
            panel.openSeriesView(main.SeriesInstanceUID, "2d")
            wait_until(lambda: ws.activeViewport is not None and committed(ws.activeViewport, 0))
            select(ws.activeViewport, 2)
    wait_until(lambda: ws.activeViewport is not None and ws.activeViewport.loadState == "ready")
    view = ws.activeViewport
    select(view, 4)
    text = view.textAnnotationController
    text.setAnnotationText("Frame five")
    text.addAnnotation(16, 8, 100, 38)
    assert len(text.annotationItems) == 1
    select(view, 1)
    assert not text.annotationItems
    select(view, 4)
    assert len(text.annotationItems) == 1
    manager = app.workspaceDocumentController
    doc = tmp_path / "saved.voxworkspace"
    assert manager.save_to(doc)
    wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    assert manager.restore_from(doc)
    wait_until(lambda: not manager.busy, timeout=20000)
    assert not manager.isError, manager.message
    wait_until(lambda: ws.activeViewport is not None and committed(ws.activeViewport, 4))
    current = ws.activeViewport
    assert not ws.activeTab.playing
    assert current._frame_meta.instance_meta.frame_index == 1
    assert current._frame_meta.instance_meta.sop_instance_uid == extra.SOPInstanceUID
    assert len(current.textAnnotationController.annotationItems) == 1
    select(current, 1)
    assert not current.textAnnotationController.annotationItems
    assert not warnings, warnings


@pytest.mark.parametrize("missing_number", [False, True])
def test_relocated_clips_keep_saved_frame_and_annotation_when_names_reverse(scene, tmp_path, missing_number):
    window, app, warnings = scene
    a = clip((31, 69))
    b = clip((145, 183), parent=a, interval=75)
    b.InstanceNumber = a.InstanceNumber
    if missing_number:
        del a.InstanceNumber, b.InstanceNumber
    folder, moved = tmp_path / "input", tmp_path / "relocated"
    view = open_images(app, folder, a, b)
    select(view, 3)
    assert view._frame_meta.instance_meta.sop_instance_uid == b.SOPInstanceUID
    text = view.textAnnotationController
    text.setAnnotationText("B, second frame")
    text.addAnnotation(16, 8, 100, 38)
    assert len(text.annotationItems) == 1
    manager = app.workspaceDocumentController
    doc = tmp_path / "relocate.voxworkspace"
    assert manager.save_to(doc)
    wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    moved.mkdir()
    (folder / "image-0.dcm").rename(moved / "Z.dcm")
    (folder / "image-1.dcm").rename(moved / "A.dcm")
    assert manager.restore_from(doc, extra_paths=[moved])
    wait_until(lambda: not manager.busy, timeout=20000)
    assert not manager.isError, manager.message
    ws = app.workspaceController
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 3))
    current = ws.activeViewport
    assert current._frame_meta.instance_meta.sop_instance_uid == b.SOPInstanceUID
    assert current._frame_meta.instance_meta.frame_index == 1
    assert ws.activeTab.cine.info["timeMs"] == 75
    assert len(current.textAnnotationController.annotationItems) == 1
    wait_until(lambda: center(window, current) == (183,) * 3)
    select(current, 1)
    assert current._frame_meta.instance_meta.sop_instance_uid == a.SOPInstanceUID
    assert not current.textAnnotationController.annotationItems
    wait_until(lambda: center(window, current) == (69,) * 3)
    assert not warnings, warnings


def test_unreadable_first_file_does_not_initially_hide_second_clip(scene, tmp_path):
    window, app, warnings = scene
    bad = clip()
    bad.NumberOfFrames = 0
    good = clip((84, 94), parent=bad)
    view = open_images(app, tmp_path / "bad-first", bad, good)
    wait_until(lambda: committed(view, 1) and center(window, view) == (84, 84, 84))
    assert view._frame_meta.instance_meta.sop_instance_uid == good.SOPInstanceUID
    assert app.panelController.canOpenSeriesView(good.SeriesInstanceUID, "tag")
    assert not warnings, warnings


def test_wider_export_scope_requires_its_own_identity_choice(scene, tmp_path):
    from pathlib import Path
    window, app, warnings = scene
    first = clip()
    second = clip((25, 105), parent=first)
    view = open_images(app, tmp_path / "images", first, second)
    select(view, 4)
    app.settingsController.setValue("export", "directory", str(tmp_path / "out"))
    controller = app.seriesExportController
    controller.openSeries(first.SeriesInstanceUID)
    assert controller.exportScope == "frame"
    checkbox = find(window, "exportAnonymous")
    click(window, checkbox)
    assert not checkbox.property("checked")
    click(window, find(window, "exportScopeSeries"))
    assert controller.exportScope == "series"
    assert find(window, "exportFormat").property("currentIndex") == 1
    click(window, find(window, "startExport"))
    wait_until(lambda: not controller.busy and controller.outputDirectory, timeout=10000)
    files = list(Path(controller.outputDirectory).glob("*.png"))
    assert len(files) == 5
    assert all("PatientID" not in QImage(str(p)).textKeys() for p in files)
    assert checkbox.property("checked") and not warnings, warnings


@pytest.mark.parametrize("scope", ["frame", "clip", "series"])
def test_dialog_exports_confirmed_frame_or_clip_and_dicom_never_crops(scene, tmp_path, scope):
    from pathlib import Path
    window, app, warnings = scene
    first = clip()
    second = clip((25, 105), parent=first)
    view = open_images(app, tmp_path / "images", first, second)
    select(view, 4)
    app.settingsController.setValue("export", "directory", str(tmp_path / "exports"))
    controller = app.seriesExportController
    controller.openSeries(first.SeriesInstanceUID)
    fmt = find(window, "exportFormat")
    assert controller.exportScope == "frame" and fmt.property("currentIndex") == 1
    assert not fmt.isEnabled()
    assert find(window, "exportClipHint").isVisible()
    controller.startExport("dicom", False)
    assert not controller.busy and not controller.outputDirectory
    assert (controller.sourceFileCount, controller.selectedFrameCount) == (1, 1)
    assert "片段 2/2 · 帧 2/2" in find(window, "exportSelectionCount").property("text")
    assert "1" in find(window, "exportOutputCount").property("text")
    if scope != "frame":
        click(window, find(window, "exportScopeClip"))
        assert "片段 2/2" in find(window, "exportSelectionCount").property("text")
        assert fmt.isEnabled()
        fmt.setProperty("currentIndex", 0)
        wait_until(lambda: controller.exportScope == "clip")
        assert controller.sourceFrameCount == controller.selectedFrameCount == 2
        assert "完整" in find(window, "exportOutputCount").property("text")
        if scope == "series":
            click(window, find(window, "exportScopeSeries"))
            assert controller.selectedFrameCount == 5 and controller.sourceFileCount == 2
        else:
            fmt.setProperty("currentIndex", 1)
    click(window, find(window, "exportAnonymous"))
    click(window, find(window, "startExport"))
    wait_until(lambda: not controller.busy)
    assert controller.outputDirectory, controller.message
    files = sorted(Path(controller.outputDirectory).iterdir())
    if scope != "series":
        assert [QImage(str(f)).pixelColor(10, 6).red() for f in files] == ([105] if scope == "frame" else [25, 105])
    else:
        assert [int(pydicom.dcmread(f).NumberOfFrames) for f in files] == [3, 2]
    assert not warnings, warnings


@pytest.mark.parametrize("storage", ["SC", "RGB-SC", "RGB-planar"])
def test_scanned_thumbnail_rechecks_only_the_addressed_plane(qt_app, tmp_path, monkeypatch, storage):
    from isotome_core import ordinary_frames
    from voxplane.service.thumbnail_service import ThumbnailRequest, ThumbnailService

    ds, colors = spatial_capture(storage)
    series, = scan(tmp_path / "in", ds).series
    middle = series.instances[1]
    assert middle.source_revision and middle.frame_index == 1
    original = ordinary_frames._simple_sc_planes
    checks = []

    def record(metadata, count, index):
        checks.append(index)
        return original(metadata, count, index)

    monkeypatch.setattr(ordinary_frames, "_simple_sc_planes", record)
    service = ThumbnailService()
    images = []
    service.finished.connect(lambda req, image: images.append(image))
    try:
        service.submit(ThumbnailRequest.from_scan(ds.SeriesInstanceUID, middle))
        wait_until(lambda: images)
        assert images[0].pixelColor(64, 64).getRgb()[:3] == colors[1]
        assert checks and set(checks) == {1}
        checks.clear()
        service.submit(ThumbnailRequest(ds.SeriesInstanceUID, middle.path, 1))
        wait_until(lambda: len(images) == 2)
        assert not images[1].isNull() and None in checks
    finally:
        service.shutdown()


def test_unscanned_spatial_thumbnail_rejects_invalid_neighbour(qt_app, tmp_path):
    from isotome_core.source_identity import file_revision
    from voxplane.service.thumbnail_service import ThumbnailRequest, ThumbnailService

    ds, _ = spatial_capture("RGB-SC")
    del ds.PerFrameFunctionalGroupsSequence[0].PlanePositionSequence
    path = tmp_path / "invalid.dcm"
    ds.save_as(path, enforce_file_format=True)
    with pytest.raises(ValueError):
        read_series_thumbnail(path, 1)
    # A live file revision alone says nothing about the other planes.
    service = ThumbnailService()
    images = []
    service.finished.connect(lambda req, image: images.append(image))
    try:
        service.submit(ThumbnailRequest(ds.SeriesInstanceUID, path, 1, file_revision(path)))
        wait_until(lambda: images)
        assert images[0].isNull()
    finally:
        service.shutdown()


def test_thumbnail_rejects_replacement_before_read(qt_app, tmp_path):
    from voxplane.service.thumbnail_service import ThumbnailService, ThumbnailRequest
    ds = clip()
    series, = scan(tmp_path / "in", ds).series
    middle = series.instances[1]
    other = clip((235, 235, 235))
    other.save_as(middle.path, enforce_file_format=True)
    service = ThumbnailService()
    images = []
    service.finished.connect(lambda req, image: images.append(image))
    try:
        service.submit(ThumbnailRequest(ds.SeriesInstanceUID, middle.path, 1, middle.source_revision))
        wait_until(lambda: images)
        assert images[0].isNull()
    finally:
        service.shutdown()


def test_changing_format_never_expands_one_photo_to_all_files(scene, tmp_path):
    from pathlib import Path
    from test_photo_review import photo
    window, app, warnings = scene
    first, _ = photo(flag="YES")
    current, _ = photo(flag="NO")
    current.StudyInstanceUID = first.StudyInstanceUID
    current.SeriesInstanceUID = first.SeriesInstanceUID
    current.InstanceNumber = 2
    view = open_images(app, tmp_path / "in", first, current)
    select(view, 1)
    app.settingsController.setValue("export", "directory", str(tmp_path / "exports"))
    c = app.seriesExportController
    c.openSeries(first.SeriesInstanceUID)
    assert c.exportScope == "frame" and "NO" in c.pixelNotice
    assert "图像 2/2" in find(window, "exportSelectionCount").property("text")
    click(window, find(window, "exportScopeSeries"))
    assert "YES" in c.pixelNotice
    click(window, find(window, "exportScopeFrame"))
    assert "NO" in c.pixelNotice
    fmt = find(window, "exportFormat")
    fmt.setProperty("currentIndex", 1)
    fmt.setProperty("currentIndex", 0)
    assert c.exportScope == "frame" and c.sourceFileCount == 1
    click(window, find(window, "exportAnonymous"))
    click(window, find(window, "startExport"))
    wait_until(lambda: not c.busy)
    assert c.outputDirectory, c.message
    file, = Path(c.outputDirectory).iterdir()
    assert pydicom.dcmread(file).SOPInstanceUID == current.SOPInstanceUID
    assert not warnings, warnings
