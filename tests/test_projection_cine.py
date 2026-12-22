"""Classic XA and XRF show stored frames, never silently computed subtraction."""
import numpy as np
import pydicom
from pydicom import uid
from pydicom.dataset import Dataset
from pydicom.encaps import encapsulate
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from basic_images import image, open_images, scan
from test_dicom_tags import qt_app, wait_until
from test_multiframe_review import center, clip, committed, select
from test_pacs_qml import scene
from test_tag_qml import find, click, descendants
from voxplane.core.series_export import ExportError, ExportRequest, export_sources, export_series

XA, RF = uid.XRayAngiographicImageStorage, uid.XRayRadiofluoroscopicImageStorage


def projection(sop=XA, *, levels=(40, 115, 175), parent=None, interval=60, mask=False, derived=False):
    ds = clip(levels, sop=sop, modality="XA" if sop == XA else "RF", parent=parent, interval=interval)
    ds.ImageType = ["DERIVED" if derived else "ORIGINAL", "PRIMARY", "SINGLE PLANE"]
    ds.ImagerPixelSpacing = [.4, .2]
    if sop == XA:
        ds.PositionerMotion = "STATIC"
        ds.PositionerPrimaryAngle, ds.PositionerSecondaryAngle = -32, 18
    else:
        ds.ColumnAngulation = 13
    if mask:
        item = Dataset()
        item.MaskOperation = "AVG_SUB"
        item.MaskFrameNumbers = [1]
        ds.MaskSubtractionSequence = [item]
    return ds


def test_xa_software_uses_full_samples_without_building_gpu_textures(scene, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import QSize
    from PySide6.QtQuick import QSGRendererInterface
    from voxplane.core import scalar_display
    from voxplane.model import WindowLevel, WindowLevelChange
    from voxplane.ui import scalar_frame

    window, app, warnings = scene
    if window.rendererInterface().graphicsApi() == QSGRendererInterface.GraphicsApi.Software:
        assert scalar_frame.software_scene_graph()
    else:
        # A software-only frame can also be attached to a GPU window.
        monkeypatch.setattr(scalar_frame, "QQuickWindow", SimpleNamespace(sceneGraphBackend=lambda: "software"))
    packed = []
    pack = scalar_display.pack_scalar

    def record(pixels, *, integer_grid=False):
        assert integer_grid
        packed.append(pixels.shape)
        return pack(pixels, integer_grid=integer_grid)

    monkeypatch.setattr(scalar_display, "pack_scalar", record)
    ds = clip((320, 2048, 3072), sop=XA, modality="XA", bits=16)
    ds.BitsStored, ds.HighBit = 12, 11
    ds.WindowCenter, ds.WindowWidth = 2048, 4096
    ds.ImagerPixelSpacing = [.4, .2]
    view = open_images(app, tmp_path / "software", ds)
    provider = app.workspaceController._image_provider
    key = view.viewportId
    select(view, 1)
    wait_until(lambda: center(window, view) == (127,) * 3)
    assert not packed
    assert key + ":scalar" not in provider._images and key + ":lut" not in provider._images
    assert provider._scalar_frames[key].pixels is view._modality_pixel
    assert view._modality_pixel.shape == (64, 128) and np.all(view._modality_pixel == 2048)
    view.apply_window_level(WindowLevelChange(WindowLevel(2048, 2048), True))
    select(view, 2)
    wait_until(lambda: center(window, view) == (0,) * 3)
    assert view.inverted and view.current_window == WindowLevel(2048, 2048)
    assert view._frame_meta.instance_meta.frame_index == 2
    assert view._modality_pixel[0, 0] == 3072 and not packed
    assert view.scalarDisplay["cpuOnly"]
    for width, height in [(11, 7), (1, 2), (128, 64)]:
        output = provider.requestImage(key + ":scalar-cpu/1", QSize(), QSize(width, height))
        assert (output.width(), output.height()) == (width, height)
        assert output.pixelColor(0, 0).red() == 0
    # Until the backend is known keep the complete shader resources, even
    # if the previous software frame used the very same scalar array.
    with monkeypatch.context() as patch:
        patch.setattr(scalar_frame, "QQuickWindow", SimpleNamespace(sceneGraphBackend=lambda: ""))
        view._refresh_scalar_display()
        assert not view.scalarDisplay["cpuOnly"] and packed == [(64, 128)]
        assert key + ":scalar" in provider._images and key + ":lut" in provider._images
    view._refresh_scalar_display()
    assert view.scalarDisplay["cpuOnly"] and packed == [(64, 128)]
    assert key + ":scalar" not in provider._images and key + ":lut" not in provider._images
    assert provider._scalar_frames[key].pixels is view._modality_pixel
    assert not warnings, warnings


@pytest.mark.parametrize("sop,expected", [(XA, "RAO 32°"), (RF, "Column +13°")])
def test_different_clips_restore_angles_rate_and_original_frame(scene, tmp_path, sop, expected):
    window, app, warnings = scene
    first = projection(sop)
    next_clip = projection(sop, levels=(57, 195), parent=first, interval=120, derived=True)
    if sop == XA:
        next_clip.PositionerMotion = "DYNAMIC"
        next_clip.PositionerPrimaryAngle, next_clip.PositionerSecondaryAngle = 40, -20
        next_clip.PositionerPrimaryAngleIncrement, next_clip.PositionerSecondaryAngleIncrement = [0, 5], [0, 3]
    else:
        next_clip.ColumnAngulation = -14
    view = open_images(app, tmp_path / "cine", first, next_clip)
    assert expected in view.overlayInfo["viewPosition"]
    assert expected in find(window, "overlay-topLeft").property("text")
    assert not view.hasPhysicalSpacing and not view.showScaleBar
    assert not app.panelController.canOpenSeriesView(first.SeriesInstanceUID, "mpr")
    tab = app.workspaceController.activeTab
    tab.toolController.activateTool("play")
    assert tab.cine.info["intervalMs"] == 60
    click(window, find(window, "cineNextClip"))
    wait_until(lambda: committed(view, 3))
    assert tab.cine.info["intervalMs"] == 120
    assert "派生" in find(window, "overlay-topRight").property("text")
    click(window, find(window, "phasePlaybackButton"))
    wait_until(lambda: not tab.playing and committed(view, 4))
    wait_until(lambda: center(window, view) == (195,) * 3)
    label = find(window, "overlay-topLeft").property("text")
    assert ("LAO 45°" in label and "CAU 17°" in label if sop == XA else "Column -14°" in label)
    assert "Clip: 2 / 2" in label and "Frame: 2 / 2" in label and "120 ms" in label
    assert not warnings, warnings


@pytest.mark.parametrize("sop", [XA, RF])
def test_montage_labels_original_clip_frame_and_only_affected_mask_tiles(scene, tmp_path, sop):
    window, app, warnings = scene
    first = projection(sop)
    other = projection(sop, levels=(180, 190), parent=first, mask=True)
    if sop == XA:
        other.LossyImageCompression = "01"
    open_images(app, tmp_path / "clips", first, other)
    ws = app.workspaceController
    app.panelController.openSeriesView(first.SeriesInstanceUID, "montage")
    wait_until(lambda: ws.activeTabType == "montage" and ws.activeLoadState.status == "ready")
    view = ws.activeViewport
    wait_until(lambda: view._active_request is None and len(view._display_frames) == 5)
    window.setProperty("availableWindowWidth", 940)
    window.setProperty("availableWindowHeight", 672)
    window.resize(940, 672)
    view.setColumnCount(6)
    for locale, segment, frame, caution in [
        ("zh-CN", "片段", "帧", "未执行减影"),
        ("en-US", "Clip", "Frame", "No subtraction"),
        ("pt-BR", "Clipe", "Quadro", "não aplicou a subtração"),
    ]:
        app.languageController.selectLanguage(locale)
        QTest.qWait(90)
        badges = [t for t in descendants(window.contentItem())
                  if t.objectName().startswith("montageSourcePosition-") and t.isVisible()]
        assert len(badges) == 5
        notes = [t for t in descendants(window.contentItem())
                 if t.objectName().startswith("montageProjectionNotice-") and t.isVisible()]
        assert {t.objectName() for t in notes} == {"montageProjectionNotice-3", "montageProjectionNotice-4"}
        for index in (3, 4):
            label = find(window, f"montageSourcePosition-{index}")
            notice = find(window, f"montageProjectionNotice-{index}")
            assert f"{segment} 2/2" in label.property("text")
            assert f"{frame} {index - 2}/2" in label.property("text")
            assert caution in notice.property("text")
            source_notice = {"zh-CN": "有损压缩记录", "en-US": "Lossy compression",
                             "pt-BR": "Compressão com perdas"}[locale]
            assert (source_notice in notice.property("text")) == (sop == XA)
            assert notice.mapToScene(QPointF(0, notice.height())).y() < label.mapToScene(QPointF()).y()
            for item in (label, notice):
                assert not item.property("truncated")
                assert item.property("paintedWidth") <= item.width() + 1
                assert item.property("paintedHeight") <= item.height() + 1
    assert not warnings, warnings


@pytest.mark.parametrize("derived", [False, True])
def test_subtraction_instruction_is_disclosed_without_changing_stored_frames(scene, tmp_path, derived):
    window, app, warnings = scene
    ds = projection(mask=True, derived=derived)
    view = open_images(app, tmp_path / "in", ds)
    select(view, 1)
    wait_until(lambda: center(window, view) == (115,) * 3)
    notice = find(window, "overlay-topRight")
    assert "未执行减影" in notice.property("text")
    assert ("派生" in notice.property("text")) == derived
    assert "未执行减影" in app.exportController.pixelNotice
    app.workspaceController.activeTab.toolController.activateTool("export")
    assert "未执行减影" in find(window, "capturePixelNotice").property("text")
    click(window, find(window, "exportPng"))
    wait_until(lambda: app.exportController.screenshotPreview.ready)
    assert "未执行减影" in find(window, "previewPixelNotice").property("text")
    record = app._series_catalog.get_series(ds.SeriesInstanceUID)
    assert not view.hasPhysicalSpacing
    for anonymous in (False, True):
        for fmt in ("png", "dicom"):
            req = ExportRequest.from_sources(export_sources(record.instances), tmp_path / "out", fmt, anonymous)
            files = sorted(export_series(req).directory.iterdir())
            if fmt == "dicom":
                out = pydicom.dcmread(files[0])
                assert out.MaskSubtractionSequence[0].MaskOperation == "AVG_SUB"
                assert out.PixelData == ds.PixelData
            else:
                assert [QImage(str(f)).pixelColor(4, 8).red() for f in files] == [40, 115, 175]
    assert not warnings, warnings


def test_dicom_preview_masks_are_per_file_and_detector_aspect_is_respected(scene, tmp_path):
    window, app, warnings = scene
    first = projection(mask=True, levels=(32, 95))
    second = projection(parent=first, levels=(132, 205))
    open_images(app, tmp_path / "in", first, second)
    export = app.seriesExportController
    export.openSeries(first.SeriesInstanceUID)
    assert "未执行减影" in find(window, "exportPixelNotice").property("text")
    assert export.exportScope == "frame"
    click(window, find(window, "exportScopeSeries"))
    find(window, "exportFormat").setProperty("currentIndex", 0)
    click(window, find(window, "reviewExportFrames"))
    frame = find(window, "exportPreviewImage")
    wait_until(lambda: frame.property("ready"))
    note = find(window, "exportProjectionNotice")
    position = find(window, "exportPreviewSource")
    assert position.isVisible() and "片段 1/2 · 帧 1/2" in position.property("text")
    assert note.isVisible() and "未执行减影" in note.property("text")
    assert abs(frame.property("paintedWidth") - frame.property("paintedHeight")) < 2
    for level in (95, 132):
        click(window, find(window, "exportPreviewNext"))
        wait_until(lambda: frame.property("ready"))
        def correct():
            shot = window.grabWindow()
            p = frame.mapToScene(QPointF(frame.width() / 2, frame.height() / 2)) * shot.devicePixelRatio()
            return shot.pixelColor(p.toPoint()).red() == level
        wait_until(correct)
    assert "未执行减影" not in note.property("text")
    assert "片段 2/2 · 帧 1/2" in position.property("text")
    assert not warnings, warnings


@pytest.mark.parametrize("sop,modality", [(XA, "XA"), (RF, "RF")])
def test_single_frame_projection_is_not_a_volume(scene, tmp_path, sop, modality):
    window, app, warnings = scene
    ds = image(sop, modality, np.full((64, 128), 95, dtype="u1"))
    ds.PixelSpacing = [.3, .3]
    view = open_images(app, tmp_path / "single", ds)
    wait_until(lambda: center(window, view) == (95,) * 3)
    assert view.supportsGrayscaleWindow and not view.hasPhysicalSpacing
    assert not app.workspaceController.activeTab.playbackAvailable
    assert "Frame: 1 / 1" in find(window, "overlay-topLeft").property("text")
    assert not warnings, warnings


@pytest.mark.parametrize("sop,video", [(uid.EnhancedXAImageStorage, False), (uid.EnhancedXRFImageStorage, False), (XA, True)])
def test_enhanced_and_video_only_offer_tags_and_no_pixels(scene, tmp_path, sop, video):
    window, app, warnings = scene
    ds = projection()
    ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = sop
    if sop == uid.EnhancedXRFImageStorage:
        ds.Modality = "RF"
    if video:
        ds.file_meta.TransferSyntaxUID = uid.MPEGTransferSyntaxes[0]
        ds.PixelData = encapsulate([b"TEST"])
        ds["PixelData"].is_undefined_length = True
    snapshot = scan(tmp_path / "in", ds)
    series, = snapshot.series
    panel = app.panelController
    panel.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeTabType == "tag" and not ws.activeTab.tagController.loading)
    assert find(window, "sourceViewNotice").isVisible()
    assert ("视频" if video else "增强") in panel.seriesViewError(ds.SeriesInstanceUID, "2d")
    assert not app.exportController.canExportPng
    with pytest.raises(ExportError):
        export_series(ExportRequest.from_sources(export_sources(series.instances), tmp_path / "disallowed", "png", False))
    assert not (tmp_path / "disallowed").exists()
    assert not warnings, warnings


def test_truncated_first_clip_can_open_another_without_mislabelling_failed_frame(scene, tmp_path):
    window, app, warnings = scene
    damaged = projection()
    damaged.PixelData = bytes(2)
    next_clip = projection(parent=damaged, levels=(73, 135), mask=True)
    app.panelController.acceptPacsImport(scan(tmp_path / "in", damaged, next_clip))
    ws = app.workspaceController
    wait_until(lambda: ws.activeLoadState is not None and ws.activeLoadState.status == "error")
    assert not app.exportController.canExportPng
    action = find(window, "recoverOtherClip")
    assert action.isVisible() and "2" in action.property("text")
    click(window, action)
    wait_until(lambda: ws.activeLoadState.status == "ready" and committed(ws.activeViewport, 3))
    view = ws.activeViewport
    wait_until(lambda: center(window, view) == (73,) * 3)
    assert view.overlayInfo["clipNumber"] == 2 and view.overlayInfo["sourceFrameNumber"] == 1
    assert app.exportController.canExportPng
    assert "未执行减影" in find(window, "overlay-topRight").property("text")
    assert not warnings, warnings
