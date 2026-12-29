"""Still DICOM photographs, annotated captures and export safety."""
from io import BytesIO

import numpy as np
from PIL import Image
import pydicom
from pydicom import uid
from pydicom.encaps import encapsulate, encapsulate_extended, generate_frames
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColorSpace, QImage
from PySide6.QtTest import QTest
from isotome_core.errors import error_code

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


def _compressed_sc(sidecar):
    # Three motion frames. Put side metadata only on the last frame, with
    # multiple fragments per frame and no Basic Offset Table.
    rgb = np.zeros((3, 64, 96, 3), "u1")
    for i in range(3):
        rgb[i, 10:50, :48, i] = 190
    ds = image(uid.MultiFrameTrueColorSecondaryCaptureImageStorage, "SC", rgb, frames=True)
    ds.file_meta.TransferSyntaxUID = uid.JPEGBaseline8Bit
    ds.PhotometricInterpretation = "YBR_FULL_422"
    ds.LossyImageCompression = "01"
    ds.BurnedInAnnotation = ds.RecognizableVisualFeatures = "NO"
    frames = []
    for pixels in rgb:
        buf = BytesIO()
        Image.fromarray(pixels).save(buf, "JPEG", subsampling=1)
        frames.append(buf.getvalue())
    if sidecar:
        private = b"TEST-IDENTITY-123"
        if sidecar == "exif":
            info = Image.Exif()
            info[270] = private.decode()
            buf = BytesIO()
            Image.fromarray(rgb[2]).save(buf, "JPEG", exif=info, subsampling=1)
            frames[-1] = buf.getvalue()
        else:
            tag, payload, pos = {
                "xmp": (0xE1, b"http://ns.adobe.com/xap/1.0/\0" + private, 2),
                "iptc": (0xED, b"Photoshop 3.0\0" + private, 2),
                "comment": (0xFE, private, -2),
                "thumbnail": (0xE0, b"JFIF\0\x01\x01\0\0\1\0\1\1\1abc", 2),
            }[sidecar]
            segment = bytes([0xFF, tag]) + (len(payload) + 2).to_bytes(2, "big") + payload
            frames[-1] = frames[-1][:pos] + segment + frames[-1][pos:]
        with Image.open(BytesIO(frames[-1])) as decoded:
            decoded.load()
            if sidecar == "exif":
                assert decoded.getexif()[270] == private.decode()
    ds.PixelData = encapsulate(frames, fragments_per_frame=3, has_bot=False)
    return ds


@pytest.mark.parametrize("entry", ["tab", "paths", "sidebar"])
@pytest.mark.parametrize("sidecar", ["exif", "xmp", "iptc", "comment", "thumbnail", None])
def test_anonymous_export_checks_every_encoded_frame(tmp_path, entry, sidecar):
    _check_anonymous_batch(tmp_path, entry, _compressed_sc(None), _compressed_sc(sidecar),
                           "export.compressedMetadata" if sidecar else None)


def input_profile(space=QColorSpace.SRgbLinear):
    data = bytearray(QColorSpace(space).iccProfile().data())
    assert data[16:24] == b"RGB XYZ "
    data[12:16] = b"scnr"
    data[84:100] = bytes(16)
    return bytes(data)


@pytest.mark.parametrize("entry", ["tab", "paths", "sidebar"])
def test_anonymous_dicom_stops_on_profile_in_second_instance(tmp_path, entry):
    source = _pixel_sc("native")
    source.ICCProfile = input_profile()
    _check_anonymous_batch(tmp_path, entry, _pixel_sc("native"), source, "export.colorProfile")


@pytest.mark.parametrize("entry", ["tab", "paths", "sidebar"])
@pytest.mark.parametrize("nested", [False, True])
def test_invalid_pixel_declaration_in_second_file_stops_the_entire_batch(tmp_path, entry, nested):
    source = _pixel_sc("native")
    if nested:
        ref = pydicom.Dataset()
        ref.ReferencedSOPClassUID = source.SOPClassUID
        ref.ReferencedSOPInstanceUID = "2.25.7128"
        ref.BurnedInAnnotation = "SYNTHETIC_781"
        source.SourceImageSequence = [ref]
    else:
        source.RecognizableVisualFeatures = ["NO", "SYNTHETIC_781"]
    _check_anonymous_batch(tmp_path, entry, _pixel_sc("native"), source, "export.pixelDeclaration")


def _pixel_sc(encoding, sidecar=None):
    rgb = np.zeros((3, 64, 96, 3), "u1")
    for i in range(3):
        rgb[i, 10:50, :48, i] = 190
    ds = image(uid.MultiFrameTrueColorSecondaryCaptureImageStorage, "SC", rgb, frames=True)
    ds.BurnedInAnnotation = ds.RecognizableVisualFeatures = "NO"
    text = b"TEST-IDENTITY-42"
    if encoding == "native":
        if sidecar:
            ds.PixelData += text
    else:
        ds.compress(uid.RLELossless, encoding_plugin="pydicom", generate_instance_uid=False)
        frames = list(generate_frames(ds.PixelData, number_of_frames=3))
        if sidecar == "header":
            frames[-1] = frames[-1][:32] + text + frames[-1][32 + len(text):]
        elif sidecar == "tail":
            frames[-1] += text
        if sidecar == "extended":
            ds.PixelData, ds.ExtendedOffsetTable, ds.ExtendedOffsetTableLengths = encapsulate_extended(frames)
            ds.ExtendedOffsetTable += text
        else:
            ds.PixelData = encapsulate(frames)
            if sidecar == "offset":
                ds.PixelData = ds.PixelData[:8] + text[:4] + ds.PixelData[12:]
    return ds


@pytest.mark.parametrize("entry", ["tab", "paths", "sidebar"])
@pytest.mark.parametrize("encoding,sidecar", [
    ("native", None), ("native", "tail"), ("rle", None), ("rle", "header"),
    ("rle", "tail"), ("rle", "offset"), ("rle", "extended"),
])
def test_anonymous_batch_rejects_unused_pixel_bytes(tmp_path, entry, encoding, sidecar):
    code = "export.pixelLength" if encoding == "native" else "export.compressedMetadata"
    _check_anonymous_batch(tmp_path, entry, _pixel_sc(encoding), _pixel_sc(encoding, sidecar),
                           code if sidecar else None)


@pytest.mark.parametrize("entry", ["tab", "paths", "sidebar"])
@pytest.mark.parametrize("keyword,bits", [("FloatPixelData", 32), ("DoubleFloatPixelData", 64)])
@pytest.mark.parametrize("mixed", [True, False])
def test_anonymous_batch_rejects_ambiguous_float_payloads(tmp_path, entry, keyword, bits, mixed):
    clean, last = image(), image()
    if not mixed:
        del last.PixelData
        last.BitsAllocated = bits
        for key in ("PixelRepresentation", "BitsStored", "HighBit"):
            del last[key]
    setattr(last, keyword, bytes(last.Rows * last.Columns * bits // 8) + b"TEST-IDENTITY-42")
    _check_anonymous_batch(tmp_path, entry, clean, last, "export.pixelLength")


def _word_sc(encoding="native", marked=False):
    words = np.tile(np.arange(4096, dtype="<u2").reshape(64, 64), (3, 1, 1))
    if marked:
        words[-1, 12:33, 7:51] |= 0x8000
    ds = image(uid.MultiFrameGrayscaleWordSecondaryCaptureImageStorage, "SC", words, frames=True)
    ds.BitsStored, ds.HighBit = 12, 11
    ds.BurnedInAnnotation = ds.RecognizableVisualFeatures = "NO"
    if encoding == "rle":
        ds.compress(uid.RLELossless, encoding_plugin="pydicom", generate_instance_uid=False)
    return ds


@pytest.mark.parametrize("entry", ["tab", "paths", "sidebar"])
@pytest.mark.parametrize("encoding", ["native", "rle"])
@pytest.mark.parametrize("marked", [False, True])
def test_anonymous_batch_checks_unused_bits_in_last_frame(tmp_path, entry, encoding, marked):
    clean, last = _word_sc(encoding), _word_sc(encoding, marked)
    np.testing.assert_array_equal(clean.pixel_array, last.pixel_array)
    _check_anonymous_batch(tmp_path, entry, clean, last, "export.unusedBits" if marked else None)


@pytest.mark.parametrize("entry", ["tab", "paths", "sidebar"])
@pytest.mark.parametrize("encoding", ["native", "rle"])
@pytest.mark.parametrize("marked", [False, True])
def test_anonymous_batch_checks_retained_code_in_second_file(tmp_path, entry, encoding, marked):
    clean, last = _pixel_sc(encoding), _pixel_sc(encoding)
    clean.PatientName = last.PatientName = "Review^Demo"
    clean.PatientID = last.PatientID = "SYNTHETIC_781"
    last.ImageType = ["ORIGINAL", "PRIMARY", "DERIVED", "SYNTHETIC_781" if marked else "MPR"]
    _check_anonymous_batch(tmp_path, entry, clean, last, "export.identifyingCode" if marked else None)


@pytest.mark.parametrize("entry", ["tab", "paths", "sidebar"])
@pytest.mark.parametrize("code_first", [False, True])
@pytest.mark.parametrize("history", [False, True])
def test_retained_code_uses_identity_from_a_removed_sequence(tmp_path, entry, code_first, history):
    evidence, coded = _pixel_sc("native"), _pixel_sc("native")
    evidence.PatientName = coded.PatientName = "Review^Demo"
    evidence.PatientID = coded.PatientID = "MAIN_781"
    previous = pydicom.Dataset()
    previous.PatientID = "SYNTHETIC_781"
    if history:
        original = pydicom.Dataset()
        original.ModifiedAttributesSequence = [previous]
        evidence.OriginalAttributesSequence = [original]
    else:
        evidence.OtherPatientIDsSequence = [previous]
    coded.ImageType = ["ORIGINAL", "PRIMARY", "DERIVED", "SYNTHETIC_781"]
    first, last = (coded, evidence) if code_first else (evidence, coded)
    _check_anonymous_batch(tmp_path, entry, first, last, "export.identifyingCode")


def _check_anonymous_batch(tmp_path, entry, clean, last, expected_error):
    from voxplane.ui.controller.export_controller import copy_dicom_series

    last.StudyInstanceUID, last.SeriesInstanceUID = clean.StudyInstanceUID, clean.SeriesInstanceUID
    last.InstanceNumber = 2
    row, = scan(tmp_path / "in", clean, last).series
    paths = tuple(dict.fromkeys(i.path for i in row.instances))
    raw = [p.read_bytes() for p in paths]
    target = tmp_path / "out"
    target.mkdir()
    keep = target / "existing.dcm"
    keep.write_bytes(b"keep")

    def export():
        if entry == "tab":
            return copy_dicom_series([row], target, anonymous=True)[0]
        request = (ExportRequest(paths, target) if entry == "paths" else
                   ExportRequest.from_sources(export_sources(row.instances), target, "dicom", True))
        return export_series(request).directory

    if expected_error:
        with pytest.raises(ExportError) as caught:
            export()
        assert error_code(caught.value) == expected_error
        assert "SYNTHETIC_781" not in str(caught.value)
        assert "TEST-IDENTITY" not in str(caught.value) and str(tmp_path) not in str(caught.value)
        assert list(target.iterdir()) == [keep]
    else:
        results = [pydicom.dcmread(p) for p in export().rglob("*.dcm")]
        assert len(results) == 2
        assert all(ds.PatientIdentityRemoved == "YES" and ds.PixelData == clean.PixelData for ds in results)
    assert keep.read_bytes() == b"keep" and raw == [p.read_bytes() for p in paths]


@pytest.mark.parametrize("encoding", ["native", "rle"])
def test_png_uses_declared_pixels_while_original_copy_preserves_all_bits(qt_app, tmp_path, encoding):
    row, = scan(tmp_path / "in", _word_sc(encoding, marked=True)).series
    path = row.first_file
    result = export_series(ExportRequest((path,), tmp_path / "out", format="png", anonymous=True))
    files = sorted(result.directory.rglob("*.png"))
    assert len(files) == 3
    # Only the third frame carries the extra plane. Compare the output
    # itself, including ancillary chunks, to both unmarked frames.
    assert files[0].read_bytes() == files[1].read_bytes() == files[2].read_bytes()
    with Image.open(files[0]) as rendered:
        assert rendered.size == (64, 64) and np.ptp(np.asarray(rendered.convert("L"))) > 0
    full = export_series(ExportRequest((path,), tmp_path / "out", anonymous=False))
    original, = full.directory.rglob("*.dcm")
    assert original.read_bytes() == path.read_bytes()


def test_render_does_not_copy_exif_and_identified_copy_is_lossless(qt_app, tmp_path):
    row, = scan(tmp_path / "in", _compressed_sc("exif")).series
    path = row.first_file
    result = export_series(ExportRequest((path,), tmp_path / "out", format="png"))
    files = list(result.directory.rglob("*.png"))
    assert len(files) == 3
    for file in files:
        assert b"TEST-IDENTITY" not in file.read_bytes()
        with Image.open(file) as rendered:
            assert rendered.size == (96, 64) and not rendered.getexif() and np.std(np.asarray(rendered)) > 0
    result = export_series(ExportRequest((path,), tmp_path / "out", anonymous=False))
    original, = result.directory.rglob("*.dcm")
    assert original.read_bytes() == path.read_bytes()


def srgb_from_linear(values, maximum):
    v = values.astype(np.float64) / maximum
    return np.rint(np.where(v <= 0.0031308, 12.92 * v, 1.055 * v ** (1 / 2.4) - 0.055) * 255).astype(np.uint8)


def test_each_photo_uses_its_own_profile_after_switch_and_return(scene, tmp_path):
    window, app, warnings = scene
    inputs = []
    for i in range(2):
        ds, source = photo(uid.VLPhotographicImageStorage, "XC", "NO")
        source[:] = [64, 128, 192]
        ds.PixelData = source.tobytes()
        ds.InstanceNumber = i + 1
        if i:
            ds.StudyInstanceUID = inputs[0].StudyInstanceUID
            ds.SeriesInstanceUID = inputs[0].SeriesInstanceUID
        else:
            ds.ICCProfile = input_profile()
        inputs.append(ds)
    view = open_images(app, tmp_path / "in", *inputs)
    cell = find(window, "imageViewport-" + view.viewportId)
    layer = next(i for i in descendants(cell) if i.objectName() == "dicomPixelLayer")

    def visible(expected):
        frame = window.grabWindow()
        if frame.isNull():
            return False
        point = layer.mapToScene(QPointF(48, 31)) * frame.devicePixelRatio()
        actual = frame.pixelColor(point.toPoint()).getRgb()[:3]
        return max(abs(v - t) for v, t in zip(actual, expected)) <= 1

    for idx in (0, 1, 0):
        view.setSliceIndex(idx)
        wait_until(lambda: view.loadState == "ready" and view._frame_meta.slice_index == idx)
        assert view._frame_meta.instance_meta.sop_instance_uid == inputs[idx].SOPInstanceUID
        assert view._modality_pixel is None
        wait_until(lambda: visible((64, 128, 192) if idx else (137, 188, 225)))
    assert not warnings, warnings


def test_input_profile_applied_once_to_all_photo_paths(qt_app, tmp_path):
    ds, source = photo(uid.VLPhotographicImageStorage, "XC", "NO")
    source[:] = [64, 128, 192]
    ds.PixelData = source.tobytes()
    ds.ICCProfile = input_profile()
    expected = srgb_from_linear(source, 255)
    series = assert_render_paths(tmp_path, ds, expected)
    request = ExportRequest.from_sources(export_sources(series.instances), tmp_path / "anon", "png", True)
    png, = export_series(request).directory.glob("*.png")
    with Image.open(png) as rendered:
        assert not rendered.info.get("icc_profile")
        np.testing.assert_array_equal(np.asarray(rendered), expected)
    copy = export_series(ExportRequest((series.first_file,), tmp_path / "original", anonymous=False))
    raw, = copy.directory.glob("*.dcm")
    assert raw.read_bytes() == series.first_file.read_bytes()


@pytest.mark.parametrize("stored", [8, 12, 16])
def test_transfer_curve_precedes_quantization_on_odd_width_rows(stored):
    from voxplane.qt_export.color_profile import display_rgb
    limit = (1 << stored) - 1
    samples = np.arange(3 * 3 * 257, dtype="u4").reshape(3, 257, 3)
    samples = ((samples * 17) % (limit + 1)).astype("u1" if stored == 8 else "<u2")
    ds = image(uid.SecondaryCaptureImageStorage, "SC", samples)
    ds.BitsStored, ds.HighBit = stored, stored - 1
    ds.ICCProfile = input_profile()
    actual = display_rgb(samples, ds)
    assert actual.dtype == np.uint8 and actual.flags.c_contiguous
    np.testing.assert_allclose(actual, srgb_from_linear(samples, limit), atol=1)


def test_palette_alpha_is_coverage_and_not_a_color_channel():
    from voxplane.qt_export.color_profile import display_rgb
    from test_color_dicom import color_dataset
    ds = color_dataset("PALETTE COLOR")
    ds.ICCProfile = input_profile()
    rgba = np.array([[64, 128, 192, 64], [32, 144, 80, 0]], "u1")
    for channel, values in zip(("Red", "Green", "Blue", "Alpha"), rgba.T):
        setattr(ds, channel + "PaletteColorLookupTableDescriptor", [2, 0, 8])
        setattr(ds, channel + "PaletteColorLookupTableData", values.tobytes())
    actual = display_rgb(np.array([[0, 1]], "u1"), ds)[0]
    np.testing.assert_allclose(actual[:, :3], srgb_from_linear(rgba[:, :3], 255), atol=1)
    np.testing.assert_array_equal(actual[:, 3], rgba[:, 3])


@pytest.mark.parametrize("label,space", [
    ("SRGB", QColorSpace.SRgb), ("ADOBERGB", QColorSpace.AdobeRgb),
    ("DISPLAYP3", QColorSpace.DisplayP3), ("ROMMRGB", QColorSpace.ProPhotoRgb)])
def test_named_color_space_and_matching_input_profile_are_equivalent(label, space):
    from voxplane.qt_export.color_profile import display_rgb
    ds, source = photo()
    source[:] = [64, 128, 192]
    ds.ColorSpace = label
    by_label = display_rgb(source, ds)
    ds.ICCProfile = input_profile(space)
    np.testing.assert_array_equal(by_label, display_rgb(source, ds))
    assert np.array_equal(by_label, source) == (label == "SRGB")


@pytest.mark.parametrize("failure", ["truncated", "device", "model", "conflict", "unknown"])
def test_unusable_color_definition_cannot_silently_change_png(qt_app, tmp_path, failure):
    ds, _ = photo(flag="NO")
    profile = input_profile()
    if failure == "unknown":
        ds.ColorSpace = "UNKNOWN"
    elif failure == "conflict":
        ds.ColorSpace = "SRGB"
        ds.ICCProfile = profile
    elif failure == "device":
        ds.ICCProfile = profile[:12] + b"prtr" + profile[16:]
    elif failure == "model":
        ds.ICCProfile = profile[:16] + b"CMYK" + profile[20:]
    else:
        ds.ICCProfile = profile[:50] + b"TEST-IDENTITY"
    series, = scan(tmp_path / "in", ds).series
    with pytest.raises(ExportError) as caught:
        export_series(ExportRequest((series.first_file,), tmp_path / "out", format="png", anonymous=True))
    assert error_code(caught.value) == "viewer.colorProfileUnsupported"
    assert "TEST-IDENTITY" not in str(caught.value) and not list((tmp_path / "out").rglob("*"))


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
