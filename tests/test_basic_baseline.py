"""Replay the synthetic rows of the original basic-viewing survey end to end."""
import csv
from pathlib import Path

import numpy as np
from PIL import Image
from pydicom import dcmwrite, uid
import pytest
from PySide6.QtCore import Qt

from basic_images import image, scan
from test_dicom_tags import qt_app
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.application.view_capabilities import view_capabilities
from voxplane.core.clip_index import clip_index
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.series_export import ExportRequest, export_series, export_sources
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker


@pytest.mark.parametrize("problem", ["missing-components", "signed-components"])
def test_corrupt_rgb_cannot_be_exported_or_displayed_as_gray(tmp_path, qt_app, problem):
    from voxplane.core.series_export import ExportError
    from voxplane.qt_export.series_thumbnail import read_series_thumbnail

    if problem == "signed-components":
        values = np.full((40, 60, 3), (255, 130, 0), dtype="u1")
        ds = image(uid.VLPhotographicImageStorage, "XC", values.view("i1"))
    else:
        ds = image(uid.SecondaryCaptureImageStorage, "CT", np.zeros((40, 60), dtype="u1"))
        ds.PhotometricInterpretation = "RGB"
    series, = scan(tmp_path / "in", ds).series
    request = ExportRequest.from_sources(export_sources(series.instances), tmp_path / "output", "png", False)
    with pytest.raises(ExportError):
        export_series(request)
    policy = view_capabilities(series)
    assert policy.permits("tag") and not policy.permits("2d")
    with pytest.raises(ValueError):
        read_series_thumbnail(series.first_file)
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("count", [16_384, 16_385])
def test_ordinary_frame_limit_never_turns_a_clip_into_a_still(tmp_path, count):
    # Pin the documented boundary independently of the kernel's limit. Small
    # frames make a full-length object inexpensive, with its index in each pixel.
    values = np.arange(count, dtype="<u2")[:, None, None]
    samples = np.broadcast_to(values, (count, 16, 16))
    ds = image(uid.UltrasoundMultiFrameImageStorage, "US", samples, frames=True)
    ds.FrameTime, ds.FrameIncrementPointer = 40, 0x00181063
    ds.WindowCenter, ds.WindowWidth = 8192, 16384
    series, = scan(tmp_path / "source", ds).series
    policy = view_capabilities(series)
    assert policy.permits("tag")
    loader = DicomLoader(maximum_cache_frames=2)
    if count == 16_385:
        assert not policy.permits("2d")
        item, = series.instances
        assert item.frame_index is None
        assert item.image_facts.reason == "viewer.frameLayoutUnsupported"
        with pytest.raises(ValueError):
            loader.read_frame(series.first_file, 0)
        return

    assert policy.permits("2d") and len(series.instances) == count
    clip, = clip_index(series).clips
    assert len(clip.positions) == count and clip.timing.times_ms[-1] == 655_320
    first = series.instances[0]
    assert all(item.cine_timing is first.cine_timing and item.image_facts is first.image_facts
               for item in series.instances)
    for index in (0, count - 1, 8192, 25, count - 2, count - 1, 0):
        item = series.instances[index]
        assert item.frame_index == index
        _, pixels = loader.read_frame(series.first_file, index, expected_instance=item)
        np.testing.assert_array_equal(pixels, samples[index])
    assert loader.cache_bytes == 2 * pixels.nbytes
    source, = export_sources(series.instances)
    assert len(source.frames("png")) == count


def survey():
    table = Path(__file__).resolve().parents[1] / "docs/validation/basic-viewing-baseline-20261218.csv"
    with table.open(encoding="utf8", newline="") as f:
        cases = [row for row in csv.DictReader(f) if row["来源"] == "合成样本"]
    assert len(cases) == 17
    return cases


@pytest.mark.parametrize("case", survey(), ids=lambda row: row["样本"])
def test_synthetic_survey_revisited(case, tmp_path, qt_app):
    count, rows, columns = (int(case[k]) for k in ("声明帧数", "行", "列"))
    assert case["Bits Stored"] == "8" and case["传输语法"] == "Explicit VR Little Endian"
    t, y, x = np.indices((count, rows, columns))
    expected = (2 * x + 3 * y + 63 * t).astype("u1")
    if case["光度解释"] == "RGB":
        expected = np.stack((expected, 255 - expected, (y + t).astype("u1")), axis=-1)
    ds = image(case["SOP Class UID"], case["Modality"], expected if count > 1 else expected[0],
               frames=count > 1)
    ds.PhotometricInterpretation = case["光度解释"]
    if count > 1:
        ds.FrameTime, ds.FrameIncrementPointer = 40, 0x00181063
    if case["样本"] in ("M02", "M03"):
        ds.PresentationIntentType = "FOR PROCESSING" if case["样本"] == "M03" else "FOR PRESENTATION"
    if case["光度解释"] == "MONOCHROME1":
        expected = 255 - expected
    snapshot = scan(tmp_path / "in", ds)
    series, = snapshot.series
    assert len(series.instances) == count
    policy = view_capabilities(series)
    if case["样本"] == "M03":
        assert policy.reason == "basic.processing" and not policy.permits("2d")
        assert policy.permits("tag")
        return
    if case["样本"] == "M04":
        # Intra-oral images remain on the generic fallback, outside 2.15–2.17.
        assert not policy.presentation_only
    else:
        assert policy.permits("2d") and not policy.permits("mpr")
        assert all(not i.ct_hu_pixels for i in series.instances)
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    worker = DicomRenderWorker(catalog, VolumeManager())
    output, errors = [], []
    worker.render_finished.connect(output.append, Qt.DirectConnection)
    worker.render_failed.connect(errors.append, Qt.DirectConnection)
    for n in ((0, 2, 1, 0) if count == 3 else (0,)):
        worker.handleRenderRequest(StackRenderRequest(request_id="survey", viewport_id="v",
                                                     series_uid=ds.SeriesInstanceUID, slice_index=n,
                                                     window=None, inverted=False))
        assert not errors
        result = output.pop()
        meta = result.frame_meta.instance_meta
        assert meta.sop_instance_uid == ds.SOPInstanceUID
        assert (meta.frame_index or 0) == n
        if case["样本"] == "M04":
            assert result.image.shape == (rows, columns)
            return
        np.testing.assert_array_equal(result.image, expected[n])
    request = ExportRequest.from_sources(export_sources(series.instances), tmp_path / "output", "png", False)
    files = sorted(export_series(request).directory.glob("*.png"))
    assert len(files) == count
    for n, path in enumerate(files):
        with Image.open(path) as raster:
            np.testing.assert_array_equal(np.asarray(raster), expected[n])


def odd_frame_cases():
    objects = (
        (uid.UltrasoundMultiFrameImageStorage, "US", 8, False),
        (uid.UltrasoundMultiFrameImageStorage, "US", 16, False),
        (uid.XRayAngiographicImageStorage, "XA", 12, False),
        (uid.XRayRadiofluoroscopicImageStorage, "RF", 12, False),
        (uid.MultiFrameGrayscaleByteSecondaryCaptureImageStorage, "OT", 8, False),
        (uid.MultiFrameGrayscaleWordSecondaryCaptureImageStorage, "OT", 16, False),
        (uid.MultiFrameGrayscaleWordSecondaryCaptureImageStorage, "OT", 12, True),
    )
    for syntax in (uid.ExplicitVRLittleEndian, uid.ImplicitVRLittleEndian, uid.ExplicitVRBigEndian,
                   uid.RLELossless, uid.JPEGLSLossless, uid.JPEG2000Lossless):
        for sop, modality, bits, signed in objects:
            yield sop, modality, bits, signed, syntax, "OB" if bits == 8 else "OW"
            if syntax == uid.ExplicitVRBigEndian and bits == 8:
                yield sop, modality, bits, signed, syntax, "OW"


@pytest.mark.parametrize("sop,modality,bits,signed,syntax,vr", tuple(odd_frame_cases()))
def test_odd_grayscale_frames_preserve_samples_and_png_order(qt_app, tmp_path, sop, modality, bits, signed, syntax, vr):
    # 47 x 65 makes every other byte frame start at an odd offset. Only the full
    # pixel element is padded. In big-endian OW a word can straddle two frames.
    rng = np.random.default_rng(20261218 + bits)
    width = 1 << bits
    low = -width // 2 if signed else 0
    dtype = np.int16 if signed else np.uint8 if bits == 8 else np.uint16
    samples = rng.integers(low, low + width, (7, 47, 65), dtype=dtype)
    samples[:, 0, 0] = np.arange(7)
    samples[0, 0, 1], samples[-1, 0, 2] = low, low + width - 1
    samples[4] = samples[3]
    ds = image(sop, modality, samples, frames=True)
    ds.FrameIncrementPointer, ds.FrameTime = 0x00181063, 40
    ds.BitsStored, ds.HighBit = bits, bits - 1
    ds.WindowCenter, ds.WindowWidth = low + width // 2, width
    if syntax.is_compressed:
        # GDCM 3.2.1's RLE *encoder* can abort on an odd byte frame.
        ds.compress(syntax, encoding_plugin="pydicom" if syntax == uid.RLELossless else "",
                    generate_instance_uid=False)
    else:
        ds.file_meta.TransferSyntaxUID = syntax
        stored = samples
        if bits == 12:
            unused = rng.integers(0, 16, size=samples.shape, dtype=np.uint16) << 12
            stored = (samples.astype(np.uint16) & 4095) | unused
        data = stored.tobytes()
        if len(data) % 2:
            data += b"\0"
        if syntax == uid.ExplicitVRBigEndian and vr == "OW":
            data = np.frombuffer(data, dtype="u2").byteswap().tobytes()
        ds.PixelData = data
        ds["PixelData"].VR = vr
    path = tmp_path / "object.dcm"
    dcmwrite(path, ds, enforce_file_format=True)
    snapshot = list(DicomFolderScanner().scan_files([path], folder=tmp_path))[-1]
    series, = snapshot.series
    assert [i.frame_index for i in series.instances] == list(range(len(samples)))
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    worker = DicomRenderWorker(catalog, VolumeManager())
    output, errors = [], []
    worker.render_finished.connect(output.append, Qt.DirectConnection)
    worker.render_failed.connect(errors.append, Qt.DirectConnection)
    request = ExportRequest.from_sources(export_sources(series.instances), tmp_path / "output", "png", False)
    files = sorted(export_series(request).directory.glob("*.png"))
    assert len(files) == len(samples)
    for n in (6, 2, 4, 3, 0, 5, 1, 6, 0):
        worker.handleRenderRequest(StackRenderRequest(request_id="odd", viewport_id="v",
                                                     series_uid=ds.SeriesInstanceUID, slice_index=n,
                                                     window=None, inverted=False))
        assert not errors
        result = output.pop()
        assert result.frame_meta.instance_meta.frame_index == n
        np.testing.assert_array_equal(result.modality_pixel, samples[n])
        linear = (samples[n].astype(float) - low) * 255 / (width - 1)
        np.testing.assert_allclose(result.image, linear, rtol=0, atol=1)
        with Image.open(files[n]) as raster:
            np.testing.assert_array_equal(np.asarray(raster), result.image)
