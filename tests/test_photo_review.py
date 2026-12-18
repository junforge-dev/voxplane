"""Still DICOM photographs, annotated captures and export safety."""
from io import BytesIO

import numpy as np
from PIL import Image
import pydicom
from pydicom import uid
from pydicom.encaps import encapsulate
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from basic_images import image, open_images, scan
from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import find, descendants, click
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.series_export import ExportError, ExportRequest, export_series, export_sources
from voxplane.core.series_sidebar import build_sidebar_rows
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest, MontageRenderRequest
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker
from voxplane.qt_export.series_thumbnail import read_series_thumbnail


def photo(sop=uid.VLEndoscopicImageStorage, modality="ES", flag=None):
    data = np.zeros((64, 96, 3), "u1")
    for i in range(3):
        data[:, 32*i:32*(i+1), i] = 255
    # Synthetic burned-in letter E. Hiding the viewer overlay cannot remove it.
    data[5:16, 5:7, :] = 255
    data[5:16:5, 5:12, :] = 255
    ds = image(sop, modality, data)
    if flag:
        ds.BurnedInAnnotation = flag
    return ds, data


def assert_render_paths(tmp_path, ds, rgb):
    snapshot = scan(tmp_path / "in", ds)
    series, = snapshot.series
    thumb = read_series_thumbnail(series.first_file)
    assert [thumb.pixelColor(x, thumb.height() // 2).getRgb()[:3] for x in (20, 64, 108)] == [
        tuple(row) for row in rgb[32, (16, 48, 80)]]
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    worker = DicomRenderWorker(catalog, VolumeManager())
    results, errors = [], []
    worker.render_finished.connect(results.append, Qt.DirectConnection)
    worker.render_failed.connect(errors.append, Qt.DirectConnection)
    for request in (StackRenderRequest, MontageRenderRequest):
        worker.handleRenderRequest(request(request_id="image", viewport_id="v", series_uid=ds.SeriesInstanceUID,
                                           slice_index=0, window=None, inverted=True, color_map="hotIron"))
        assert not errors, errors
        result = results.pop()
        assert result.modality_pixel is None and result.frame_meta.instance_meta.sop_instance_uid == ds.SOPInstanceUID
        np.testing.assert_array_equal(result.image, rgb)
    output = export_series(ExportRequest.from_sources(export_sources(series.instances), tmp_path / "plain", "png", False))
    png, = output.directory.glob("*.png")
    with Image.open(png) as raster:
        np.testing.assert_array_equal(np.asarray(raster), rgb)
    return series


@pytest.mark.parametrize("sop,modality", [(uid.VLPhotographicImageStorage, "XC"), (uid.VLEndoscopicImageStorage, "ES")])
@pytest.mark.parametrize("subsampling", [0, 1, 2], ids=["444", "422", "420"])
def test_jpeg_photo_uses_codestream_color_once(qt_app, tmp_path, sop, modality, subsampling):
    ds, source = photo(sop, modality)
    jpeg = BytesIO()
    Image.fromarray(source).save(jpeg, format="JPEG", quality=95, subsampling=subsampling)
    # Match DCMTK img2dcm's DICOM declaration even when JPEG chroma sampling differs.
    ds.file_meta.TransferSyntaxUID = uid.JPEGBaseline8Bit
    ds.PhotometricInterpretation = "YBR_FULL_422"
    ds.PixelData = encapsulate([jpeg.getvalue()])
    with Image.open(jpeg) as decoded:
        expected = np.asarray(decoded.convert("RGB"))
    series = assert_render_paths(tmp_path, ds, expected)
    assert series.instances[0].image_facts.kind == modality


@pytest.mark.parametrize("sop,modality", [
    (uid.VLEndoscopicImageStorage, "ES"),
    (uid.VLPhotographicImageStorage, "XC"),
    (uid.SecondaryCaptureImageStorage, "CT"),
])
def test_still_source_rgb_unchanged_in_all_paths(qt_app, tmp_path, sop, modality):
    ds, rgb = photo(sop, modality)
    series = assert_render_paths(tmp_path, ds, rgb)
    rows = build_sidebar_rows([series], "", set(), {})
    assert rows[-1]["modality"] == ("SC" if modality == "CT" else modality)
    assert "1 张" in rows[-1]["countLabel"]


@pytest.mark.parametrize("flag", ["YES", " YES", "NO", None])
def test_disclosure_and_anonymous_boundary(scene, tmp_path, flag):
    window, app, warnings = scene
    ds, expected = photo(uid.SecondaryCaptureImageStorage, "CT", flag)
    flag = flag.strip() if flag else None
    view = open_images(app, tmp_path / "in", ds)
    ws = app.workspaceController
    assert not view.supportsCtWindow and not view.hasPhysicalSpacing
    assert view.overlayInfo["presentationKind"] == "SC"
    assert not view.inverted and view._modality_pixel is None
    wait_until(lambda: ds.SeriesInstanceUID in app.panelController._thumbnails)
    def correct():
        # Switching pages destroys the old QML layer while keeping the controller.
        cell = find(window, "imageViewport-" + view.viewportId)
        layer = next(i for i in descendants(cell) if i.objectName() == "dicomPixelLayer")
        img = window.grabWindow()
        if img.isNull():
            return False
        points = [layer.mapToScene(QPointF(x, 31)) * img.devicePixelRatio() for x in (16, 48, 80)]
        return [img.pixelColor(p.toPoint()).getRgb()[:3] for p in points] == [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
    wait_until(correct)
    original = ws.activeTab.tab_config.tab_id
    ws.createTab(ds.SeriesInstanceUID, "Tags", "tag")
    wait_until(lambda: ws.activeTabType == "tag" and not ws.activeTab.tagController.loading)
    ws.activateTabId(original)
    wait_until(lambda: ws.activeViewport is view and view.loadState == "ready")
    wait_until(correct)
    ws.activeTab.toolController.activateTool("export")
    notice = find(window, "capturePixelNotice")
    assert (flag or "未说明") in notice.property("text") and "像素" in notice.property("text")
    controller = app.seriesExportController
    controller.openSeries(ds.SeriesInstanceUID)
    assert controller.pixelNotice == app.exportController.pixelNotice == notice.property("text")
    controller.previewFrame("dicom", 0)
    wait_until(lambda: controller.previewStatus != "loading")
    assert controller.previewStatus == (flag or "unknown").lower()
    controller.closeDialog()
    record = app._series_catalog.get_series(ds.SeriesInstanceUID)
    for fmt in ("png", "dicom"):
        request = ExportRequest.from_sources(export_sources(record.instances), tmp_path / "masked", fmt, True)
        if flag == "YES":
            with pytest.raises(ExportError):
                export_series(request)
            assert not (tmp_path / "masked").exists()
        else:
            file, = export_series(request).directory.iterdir()
            if fmt == "png":
                result = QImage(str(file))
                assert result.pixelColor(5, 6).getRgb()[:3] == (255, 255, 255)
                assert "PatientName" not in result.textKeys()
            else:
                result = pydicom.dcmread(file)
                assert result.PatientName != ds.PatientName
                np.testing.assert_array_equal(result.pixel_array, expected)
    assert not warnings, warnings


@pytest.mark.parametrize("keyword", ["BurnedInAnnotation", "RecognizableVisualFeatures"])
@pytest.mark.parametrize("fmt", ["png", "dicom"])
def test_padded_pixel_identity_blocks_anonymous_files(tmp_path, keyword, fmt):
    ds, _ = photo()
    setattr(ds, keyword, " YES")
    record, = scan(tmp_path / "input", ds).series
    target = tmp_path / "anonymous"
    request = ExportRequest.from_sources(export_sources(record.instances), target, fmt, True)
    with pytest.raises(ExportError):
        export_series(request)
    assert not target.exists()


def test_full_range_export_preview_cannot_bypass_processing_restriction(scene, tmp_path):
    _, app, warnings = scene
    ds = image(uid.DigitalXRayImageStorageForProcessing)
    app._series_catalog.update(scan(tmp_path, ds))
    ctrl = app.seriesExportController
    ctrl.openSeries(ds.SeriesInstanceUID)
    ctrl.previewFrame("dicom", 0, True)
    wait_until(lambda: ctrl.previewStatus != "loading")
    assert not ctrl.previewUrl and not ctrl.previewCanWindow
    assert not warnings, warnings


@pytest.mark.parametrize("flag", ["YES", " YES", "NO", None])
def test_screenshot_shows_actual_burn_risk_and_preserves_colors(scene, tmp_path, flag):
    window, app, warnings = scene
    ds, _ = photo(flag=flag)
    flag = flag.strip() if flag else None
    view = open_images(app, tmp_path / "sources", ds)
    app.workspaceController.activeTab.toolController.activateTool("export")
    exposure = find(window, "capturePixelNotice")
    assert (flag or "未说明") in exposure.property("text")
    exporter = app.exportController
    click(window, find(window, "exportPng"))
    wait_until(lambda: not exporter.busy)
    preview = exporter.screenshotPreview
    if flag == "YES":
        assert exporter.isError and not preview.ready
        assert "烧录" in exporter.message
    else:
        wait_until(lambda: preview.ready)
        assert find(window, "previewPixelNotice").property("text") == exposure.property("text")
        file = tmp_path / "visible.png"
        assert preview.save_to(file)
        picture = QImage(str(file))
        assert not picture.isNull() and "PatientName" not in picture.textKeys()
        assert picture.pixelColor(picture.width() // 2, picture.height() // 2).getRgb()[:3] == (0, 255, 0)
    assert view.loadState == "ready" and not warnings, warnings


def test_swapping_header_cannot_clear_anonymous_export_block(scene, tmp_path):
    window, app, warnings = scene
    ds, _ = photo(flag="YES")
    open_images(app, tmp_path / "sources", ds)
    app.workspaceController.activeTab.toolController.activateTool("export")
    record = app._series_catalog.get_series(ds.SeriesInstanceUID)
    other, _ = photo(flag="NO")
    other.save_as(record.first_file, enforce_file_format=True)
    click(window, find(window, "exportPng"))
    exporter = app.exportController
    wait_until(lambda: not exporter.busy)
    assert exporter.isError and not exporter.screenshotPreview.ready
    assert not warnings, warnings


@pytest.mark.parametrize("value", ["YES", " YES"])
def test_recognizable_photo_warns_even_when_no_text_is_declared(scene, tmp_path, value):
    window, app, warnings = scene
    ds, _ = photo(uid.VLPhotographicImageStorage, "XC", "NO")
    ds.RecognizableVisualFeatures = value
    open_images(app, tmp_path / "sources", ds)
    app.workspaceController.activeTab.toolController.activateTool("export")
    assert "可识别" in find(window, "capturePixelNotice").property("text")
    click(window, find(window, "exportPng"))
    exporter = app.exportController
    wait_until(lambda: not exporter.busy)
    assert exporter.isError and not exporter.screenshotPreview.ready
    assert not warnings, warnings
