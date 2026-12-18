"""Compare bundled public examples against raw samples, LUT arithmetic and Pillow."""
from io import BytesIO
import shutil

import numpy as np
from PIL import Image
import pydicom
from pydicom import uid
from pydicom.dataset import Dataset
from pydicom.encaps import generate_frames
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage

from basic_images import image, open_images
from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import descendants, find
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.series_export import ExportRequest, export_series, export_sources
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest, MontageRenderRequest
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker
from voxplane.qt_export.series_thumbnail import read_series_thumbnail


def copy_fixture(name, folder):
    source = pydicom.data.get_testdata_file(name + ".dcm", download=False)
    assert source, "Test needs a local pydicom fixture"
    folder.mkdir()
    target = folder / "input.dcm"
    shutil.copyfile(source, target)
    snapshot = list(DicomFolderScanner().scan_files([target], folder=folder))[-1]
    return pydicom.dcmread(target), snapshot


def rgb_truth(ds):
    h, w = ds.Rows, ds.Columns
    if ds.PhotometricInterpretation == "RGB":
        raw = np.frombuffer(ds.PixelData, np.uint8, h * w * 3)
        if ds.PlanarConfiguration == 1:
            return raw.reshape(3, h, w).transpose(1, 2, 0).copy()
        return raw.reshape(h, w, 3)
    if ds.PhotometricInterpretation == "PALETTE COLOR":
        assert ds.BitsAllocated == 8
        lut = np.column_stack([np.frombuffer(ds.get(c + "PaletteColorLookupTableData"), "<u2")
                               for c in ("Red", "Green", "Blue")])
        assert lut.shape == (256, 3)
        indices = np.frombuffer(ds.PixelData, np.uint8, h*w).reshape(h, w)
        return ((lut[indices].astype(np.uint32) + 128) // 257).astype(np.uint8)
    assert ds.file_meta.TransferSyntaxUID == uid.JPEG2000Lossless
    data = next(generate_frames(ds.PixelData, number_of_frames=1))
    with Image.open(BytesIO(data)) as src:
        return np.asarray(src.convert("RGB"))


@pytest.mark.parametrize("sample", ["ExplVR_BigEnd", "examples_rgb_color", "examples_palette", "examples_jpeg2k"])
def test_static_us_color_paths(qt_app, tmp_path, sample):
    ds, snapshot = copy_fixture(sample, tmp_path / "input")
    expected = rgb_truth(ds)
    series, = snapshot.series
    instance, = series.instances
    assert instance.image_facts.kind == "US" and not instance.image_facts.calibrated
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    worker = DicomRenderWorker(catalog, VolumeManager())
    output, errors = [], []
    worker.render_finished.connect(output.append, Qt.DirectConnection)
    worker.render_failed.connect(errors.append, Qt.DirectConnection)
    for cls in (StackRenderRequest, MontageRenderRequest):
        worker.handleRenderRequest(cls(request_id="img", viewport_id="v", series_uid=ds.SeriesInstanceUID,
                                       slice_index=0, window=None, inverted=True, color_map="hotIron"))
        assert not errors
        result = output.pop()
        assert result.frame_meta.instance_meta.frame_index is None
        np.testing.assert_array_equal(result.image, expected)
    reference = QImage(expected.tobytes(), ds.Columns, ds.Rows, ds.Columns * 3, QImage.Format_RGB888)
    thumb = read_series_thumbnail(instance.path)
    assert thumb == reference.scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    request = ExportRequest.from_sources(export_sources(series.instances), tmp_path / "output", "png", False)
    png, = export_series(request).directory.glob("*.png")
    with Image.open(png) as raster:
        np.testing.assert_array_equal(np.asarray(raster), expected)


@pytest.mark.parametrize("sop,modality", [(uid.UltrasoundImageStorage, "US"), (uid.SecondaryCaptureImageStorage, "CT")])
def test_dark_grayscale_stills_keep_their_levels_in_thumbnail_and_png(qt_app, tmp_path, sop, modality):
    from basic_images import scan
    expected = np.full((32, 128), 55, dtype="u1")
    ds = image(sop, modality, expected)
    series, = scan(tmp_path / "source", ds).series
    assert read_series_thumbnail(series.first_file).pixelColor(64, 16).red() == 55
    request = ExportRequest.from_sources(export_sources(series.instances), tmp_path / "raw", "png", False)
    png, = export_series(request).directory.glob("*.png")
    with Image.open(png) as raster:
        np.testing.assert_array_equal(np.asarray(raster), expected)


@pytest.mark.parametrize("regional", [True, False])
def test_gray_us_window_and_region_scale(scene, tmp_path, regional):
    window, app, warnings = scene
    ds = image(uid.UltrasoundImageStorage, "US", np.arange(4096, dtype=np.uint8).reshape(64, 64))
    if regional:
        region = Dataset()
        region.RegionLocationMinX0, region.RegionLocationMinY0 = 10, 14
        region.RegionLocationMaxX1, region.RegionLocationMaxY1 = 31, 42
        region.PhysicalUnitsXDirection = region.PhysicalUnitsYDirection = 3
        region.PhysicalDeltaX, region.PhysicalDeltaY = .1, .2
        ds.SequenceOfUltrasoundRegions = [region]
    ds.PixelSpacing = [.25, .25]
    view = open_images(app, tmp_path / "source", ds)
    assert view.overlayInfo["presentationKind"] == "US" and view.supportsGrayscaleWindow
    assert not view.showScaleBar and not view.hasPhysicalSpacing
    assert not view.supportsCtWindow
    tools = app.workspaceController.activeTab.toolController
    assert "measure" not in {i["toolType"] for i in tools.tools}
    note = find(window, "overlay-topRight")
    if regional:
        assert "分区" in note.property("text")
    else:
        assert "分区" not in note.property("text")
    cell = find(window, "imageViewport-" + view.viewportId)
    layer = next(i for i in descendants(cell) if i.objectName() == "dicomPixelLayer")
    def displayed_gray():
        screenshot = window.grabWindow()
        point = layer.mapToScene(QPointF(32.5, 29.5)) * screenshot.devicePixelRatio()
        return screenshot.pixelColor(point.toPoint()).red()
    wait_until(lambda: 80 < displayed_gray() < 115)
    view.applyWindowPreset(140, 90)
    wait_until(lambda: view.loadState == "ready" and view.windowCenter == 140 and displayed_gray() < 20)
    assert not warnings, warnings
