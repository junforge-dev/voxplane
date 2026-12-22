import numpy as np
import pytest

from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.export_images import frame_image
from voxplane.core.series_thumbnail import read_series_thumbnail
from test_dicom_tags import make_dicom
from test_pet_fusion import paired_series


@pytest.mark.parametrize("polarity", ["MONOCHROME2", "MONOCHROME1"])
@pytest.mark.parametrize("encoding", ["explicit", "implicit", "rle", "deflated"])
def test_classic_hu_ct_without_voi_keeps_one_default_window_across_slices(tmp_path, polarity, encoding):
    from pydicom import uid
    from PySide6.QtGui import QImage
    from voxplane.core.series_export import export_series, ExportRequest

    paths, expected = [], []
    for index, (low, high) in enumerate(((-1024, 3071), (-800, 120), (35, 45)), 1):
        path = tmp_path / f"ct-{index}.dcm"
        ds = make_dicom(path, index=index, implicit=encoding == "implicit")
        del ds.NumberOfFrames, ds.WindowCenter, ds.WindowWidth
        ds.PhotometricInterpretation, ds.RescaleType = polarity, "HU"
        ds.BitsStored, ds.HighBit = 16, 15
        ds.ImagePositionPatient = [0, 0, index]
        ds.PixelPaddingValue = 65535
        ds.Rows, ds.Columns = 96, 112
        hu = [low, 35, 40, 45, high]
        values = np.array([65535, *(v + 1024 for v in hu), 65535], dtype="<u2")
        ds.PixelData = np.tile(np.repeat(values, 16), (96, 1)).tobytes()
        if encoding == "rle":
            ds.compress(uid.RLELossless, encoding_plugin="pydicom")
        elif encoding == "deflated":
            ds.file_meta.TransferSyntaxUID = uid.DeflatedExplicitVRLittleEndian
        ds.save_as(path, enforce_file_format=True)
        paths.append(path)
        # Application fallback 40/400. Padding is black for both polarities.
        direction = 1 if polarity == "MONOCHROME2" else -1
        levels = [min(400, max(0, 200 + direction * (v - 40))) * 255 // 400 for v in hu]
        expected.append([0, *levels, 0])
        loader = DicomLoader()
        header, pixels = loader.read_frame(path)
        frame = loader.load_dataset(header, None, False, modality_pixels=pixels)
        assert frame.image[48, 8::16].tolist() == expected[-1]

    def centers(image):
        assert not image.isNull()
        return [image.pixelColor(int((i + .5) * image.width() / 7), image.height() // 2).red()
                for i in range(7)]

    result = export_series(ExportRequest(tuple(paths), tmp_path / "png", "png", True))
    images = [QImage(str(file)) for file in sorted(result.directory.glob("*.png"))]
    assert [centers(image) for image in images] == expected
    assert [centers(read_series_thumbnail(path)) for path in paths] == expected
    legacy = export_series(ExportRequest(tuple(paths), tmp_path / "range", "png", True,
                                         ct_per_frame_range=True))
    images = [QImage(str(file)) for file in sorted(legacy.directory.glob("*.png"))]
    middle = [66, 232, 127] if polarity == "MONOCHROME2" else [188, 22, 127]
    assert [centers(image)[3] for image in images] == middle
    assert all(centers(image)[0] == centers(image)[-1] == 0 for image in images)


@pytest.mark.parametrize("function,width,slope,expected", [
    (None, 1, 1, [0, 0, 255, 255, 255]),
    ("LINEAR", 3, 1, [0, 63, 191, 255, 255]),
    ("LINEAR_EXACT", 4, 1, [0, 63, 127, 191, 255]),
    ("SIGMOID", 2, 1, [4, 30, 127, 224, 250]),
    ("SIGMOID", .25, .125, [4, 30, 127, 224, 250]),
    ("LINEAR_EXACT", .5, .125, [0, 63, 127, 191, 255]),
])
def test_source_voi_for_loaded_exported_and_thumbnail_pixels(tmp_path, function, width, slope, expected):
    path = tmp_path / "voi.dcm"
    ds = make_dicom(path)
    ds.NumberOfFrames = 1
    ds.Rows, ds.Columns = 32, 5
    stored = np.tile(np.arange(5, dtype=np.uint16), (32, 1))
    ds.RescaleSlope, ds.RescaleIntercept = slope, -2 * slope
    ds.WindowCenter, ds.WindowWidth = 0, width
    if function is not None:
        ds.VOILUTFunction = function
    ds.PixelData = stored.tobytes()
    ds.save_as(path, enforce_file_format=True)

    loader = DicomLoader()
    header, samples = loader.read_frame(path)
    loaded = loader.load_dataset(header, None, False, modality_pixels=samples)
    assert loaded.image[0].tolist() == expected
    assert loaded.window.width == width
    assert loaded.instance_meta.voi_lut_function == (function or "LINEAR")
    exported = frame_image(stored, ds)
    assert [exported.pixelColor(x, 0).red() for x in range(5)] == expected
    # Each source column occupies four thumbnail columns. Check centers on
    # a constant slab below to avoid blending unequal neighbors in Qt.
    ds.PixelData = np.repeat(stored, 4, axis=1).tobytes()
    ds.Columns = 20
    ds.save_as(path, enforce_file_format=True)
    thumbnail = read_series_thumbnail(path)
    assert [thumbnail.pixelColor(16*x+7, 8).red() for x in range(5)] == expected


def test_non_hu_ct_without_source_window_uses_quantitative_range(tmp_path):
    ds = make_dicom(tmp_path / "derived.dcm")
    ds.RescaleType = "MGML"
    del ds.WindowCenter, ds.WindowWidth
    values = np.linspace(.1, .2, 100, dtype=np.float32).reshape(10, 10)
    result = DicomLoader().load_dataset(ds, None, False, modality_pixels=values)
    assert result.window.center == pytest.approx(.15)
    assert result.window.width == pytest.approx(.098)
    assert (result.image.min(), result.image.max()) == (0, 255)


@pytest.mark.parametrize("function,center,width", [("LINEAR", 128, 256), ("LINEAR_EXACT", 127.5, 255)])
@pytest.mark.parametrize("inverted", [False, True])
def test_eight_bit_identity_window_preserves_every_level(function, center, width, inverted):
    from voxplane.model import WindowLevel
    ramp = np.arange(256, dtype=np.uint8)
    actual = DicomLoader.apply_window(ramp, WindowLevel(center, width), inverted, voi_lut_function=function)
    np.testing.assert_array_equal(actual, 255 - ramp if inverted else ramp)


@pytest.mark.parametrize("photometric", ["MONOCHROME1", "MONOCHROME2"])
def test_ct_voi_reaches_cached_montage_mpr_and_pet_ct_fusion(paired_series, photometric):
    import pydicom
    from voxplane.core.pet_reconstruction import PetReconstructor
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.model import MontageRenderRequest, MprPlane, MprRenderRequest, WindowLevel
    from voxplane.model.render_models import PetBatchRenderRequest
    from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker

    catalog, ct, pet = paired_series
    for instance in ct.instances:
        ds = pydicom.dcmread(instance.path)
        ds.PhotometricInterpretation = photometric
        ds.WindowCenter, ds.WindowWidth, ds.VOILUTFunction = 1000, 2000, "SIGMOID"
        ds.save_as(instance.path, enforce_file_format=True)

    volumes = VolumeManager()
    worker = DicomRenderWorker(catalog, volumes)
    results = []
    worker.render_finished.connect(results.append)
    options = dict(viewport_id="view", series_uid=ct.series_instance_uid, inverted=False)
    for request_id, window in (("source", None), ("cached", WindowLevel(500, 1000))):
        worker.handleRenderRequest(MontageRenderRequest(
            **options, request_id=request_id, slice_index=1, window=window))
    worker.handleRenderRequest(MprRenderRequest(**options, request_id="mpr",
        plane=MprPlane.AXIAL, window=None, mpr_frame=None))
    assert len(results) == 3

    batch = PetReconstructor(catalog, volumes).render(PetBatchRenderRequest(
        request_id="batch", viewport_id="fusion", series_uid=pet.series_instance_uid,
        ct_series_uid=ct.series_instance_uid, viewports=(("ct", "ct"), ("fusion", "fused")),
        opacity=0))
    results.append(batch.frames[0])
    for result in results:
        assert result.frame_meta.instance_meta.voi_lut_function == "SIGMOID"
        window = result.frame_meta.window
        values = result.modality_pixel.astype(float)
        exponent = 4 if photometric == "MONOCHROME1" else -4
        expected = 255 / (1 + np.exp(exponent * (values - window.center) / window.width))
        np.testing.assert_array_equal(result.image, np.nan_to_num(expected).astype(np.uint8))
    np.testing.assert_array_equal(batch.frames[1].image, np.repeat(batch.frames[0].image[..., None], 3, axis=-1))


@pytest.mark.parametrize("photometric", ["MONOCHROME1", "MONOCHROME2"])
@pytest.mark.parametrize("mode", ["window", "window-and-lut", "auto", "lut", "all-padding-lut",
                                  "uncalibrated-ct-lut", "hu-ct-lut"])
def test_padding_and_source_polarity_in_png_and_thumbnail(tmp_path, photometric, mode):
    from pydicom.dataset import Dataset
    from PySide6.QtGui import QImage
    from voxplane.core.series_export import export_series, ExportRequest
    path = tmp_path / "padding.dcm"
    ds = make_dicom(path)
    ds.Modality = "CT" if mode.endswith("ct-lut") else "DX"
    if mode == "hu-ct-lut":
        ds.RescaleType = "HU"
    ds.PhotometricInterpretation = photometric
    ds.NumberOfFrames = 1
    ds.RescaleSlope, ds.RescaleIntercept = 2, -2
    ds.PixelPaddingValue, ds.PixelPaddingRangeLimit = 4095, 4094
    samples = [4094, 4095] * 3 if mode == "all-padding-lut" else [4094, 1, 2, 3, 4, 4095]
    stored = np.tile(np.repeat(np.array(samples, np.uint16), 8), (24, 1))
    ds.Rows, ds.Columns = stored.shape
    ds.PixelData = stored.tobytes()
    if mode in {"window", "window-and-lut"}:
        ds.WindowCenter, ds.WindowWidth = 3, 6
        ds.VOILUTFunction = "LINEAR_EXACT"
    else:
        del ds.WindowCenter, ds.WindowWidth
    if mode == "uncalibrated-ct-lut":
        del ds.RescaleSlope
    if mode.endswith("lut"):
        lut = Dataset()
        lut.LUTDescriptor = [7, 0, 8]
        lut.add_new(0x00283006, "OW", np.array([17, 24, 32, 54, 70, 201, 240], "<u2").tobytes())
        ds.VOILUTSequence = [lut]
    ds.save_as(path, enforce_file_format=True)
    before = path.read_bytes()
    result = export_series(ExportRequest((path,), tmp_path / "out", "png", True))
    full = QImage(str(next(result.directory.glob("*.png"))))
    thumb = read_series_thumbnail(path)
    values = [17, 32, 70, 240] if mode in ("lut", "hu-ct-lut") else [0, 85, 170, 255]
    if photometric == "MONOCHROME1":
        values = [255 - v for v in values]
    expected = [0] * 6 if mode == "all-padding-lut" else [0, *values, 0]
    for image in (full, thumb, frame_image(stored, ds, ct_per_frame_range=True)):
        assert [image.pixelColor(int((i + .5) * image.width() / 6), image.height() // 2).red()
                for i in range(6)] == expected
    assert path.read_bytes() == before


@pytest.mark.parametrize("modality", ["CT", "DX"])
@pytest.mark.parametrize("photometric", ["MONOCHROME1", "MONOCHROME2"])
def test_stack_and_cached_montage_combine_manual_and_source_polarity(tmp_path, modality, photometric):
    from voxplane.core.dicom_scanner import _read_instance, _build_series_record
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.model import MontageRenderRequest, StackRenderRequest
    from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker
    from test_dicom_tags import catalog_for
    path = tmp_path / "mono.dcm"
    ds = make_dicom(path)
    ds.Modality, ds.PhotometricInterpretation = modality, photometric
    ds.NumberOfFrames, ds.Rows, ds.Columns = 1, 2, 5
    ds.WindowCenter, ds.WindowWidth = -1, 7
    ds.RescaleSlope, ds.RescaleIntercept = 2, -5
    ds.PixelPaddingValue = 4095
    ds.PixelData = np.tile(np.array([4095, 1, 2, 3, 4], np.uint16), (2, 1)).tobytes()
    ds.save_as(path, enforce_file_format=True)
    series = _build_series_record([_read_instance(path)])
    worker = DicomRenderWorker(catalog_for(series, tmp_path), VolumeManager())
    results = []
    worker.render_finished.connect(results.append)
    for manual in (False, True, False):
        for request in (StackRenderRequest, MontageRenderRequest):
            worker.handleRenderRequest(request(request_id="mono", viewport_id="view",
                series_uid=series.series_instance_uid, slice_index=0, inverted=manual, window=None))
            result = results.pop()
            assert result.frame_meta.inverted == manual
            assert np.isnan(result.modality_pixel[0, 0])
            combined = manual ^ (photometric == "MONOCHROME1")
            expected = [0, 191, 106, 21, 0] if combined else [0, 63, 148, 233, 255]
            assert result.image[0].tolist() == expected


@pytest.mark.parametrize("slope", [.005, -.005])
def test_subunit_ct_png_and_thumbnail_preserve_display_range(tmp_path, slope):
    from voxplane.core.series_thumbnail import read_series_thumbnail
    from voxplane.core.series_export import ExportRequest, export_series
    from PySide6.QtGui import QImage
    d = make_dicom(tmp_path / "map.dcm")
    d.Modality = "CT"
    d.NumberOfFrames = 1
    d.RescaleType = "US"
    d.ImageType = ["DERIVED", "SECONDARY", "AXIAL"]
    d.RescaleSlope, d.RescaleIntercept = slope, 0
    del d.WindowCenter, d.WindowWidth
    stored = np.tile(np.repeat(np.arange(12, dtype="<u2"), 4), (32, 1))
    d.Rows, d.Columns = stored.shape
    d.PixelData = stored.tobytes()
    path = tmp_path / "map.dcm"
    d.save_as(path, enforce_file_format=True)
    result = export_series(ExportRequest((path,), tmp_path / "out", "png", True))
    png = QImage(str(next(result.directory.glob("*.png"))))
    thumb = read_series_thumbnail(path)
    viewer = DicomLoader().load_dataset(d, None, False)
    assert np.ptp(viewer.image) == 255
    for image in (png, thumb):
        for x in range(12):
            red = image.pixelColor(int((x+.5) * image.width() / 12), image.height() // 2).red()
            assert red == int(viewer.image[16, 4*x+2])
