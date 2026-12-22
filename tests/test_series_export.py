from pathlib import Path
from threading import Event

import numpy as np
import pydicom
import pytest
from pydicom.dataset import Dataset
from pydicom.uid import CTImageStorage, RLELossless
from PySide6.QtGui import QImage

from voxplane.core.series_export import ExportCancelled, ExportError, ExportRequest, export_series
from voxplane.core.export_images import frame_image
from voxplane.ui.controller.series_export_controller import SeriesExportController
from voxplane.ui.controller.settings_controller import SettingsController
from test_dicom_tags import qt_app, make_dicom, make_series, catalog_for, wait_until


@pytest.mark.parametrize("encoding", ["explicit", "implicit", "rle"])
def test_anonymous_dicom_preserves_pixels_geometry_and_uid_references(tmp_path, encoding):
    paths, originals = [], []
    for index in (1, 2):
        path = tmp_path / f"SECRET-{index}.dcm"
        ds = make_dicom(path, index, implicit=encoding == "implicit")
        ds.PatientID = "SECRET-PATIENT"
        ds.PatientName = "SECRET^NAME"
        ds.PatientBirthDate = "19801231"
        ds.PatientAddress = "SECRET-ADDRESS"
        ds.InstitutionName = "SECRET-HOSPITAL"
        ds.AccessionNumber = "SECRET-ACCESS"
        ds.DeviceSerialNumber = "SECRET-DEVICE"
        ds.StudyDate = "20260907"
        ds.FrameOfReferenceUID = "1.2.3.99"
        ds.ImagePositionPatient = [1, 2, index * 3]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ref = Dataset()
        ref.ReferencedSOPClassUID = CTImageStorage
        ref.ReferencedSOPInstanceUID = "1.2.826.0.1.3680043.10.999.2"
        ref.PatientName = "SECRET^NESTED"
        ref.add_new((0x0011, 0x1010), "LO", "SECRET-PRIVATE")
        ds.ReferencedImageSequence = [ref]
        ds.OriginalAttributesSequence = [ref]
        ds.IconImageSequence = [ref]
        ds.add_new((0x6000, 0x3000), "OW", b"SECRET-OVERLAY ")
        ds.file_meta.SourceApplicationEntityTitle = "SECRET-AE"
        ds.preamble = b"SECRET" + b"\0" * 122
        if encoding == "rle":
            ds.compress(RLELossless, generate_instance_uid=False)
        ds.save_as(path, enforce_file_format=True)
        paths.append(path)
        originals.append(path.read_bytes())
    result = export_series(ExportRequest(tuple(paths), tmp_path / "output"))
    files = sorted(result.directory.glob("*.dcm"))
    assert result.file_count == len(files) == 2
    datasets = [pydicom.dcmread(path) for path in files]
    for original, output, raw in zip(paths, datasets, files):
        source = pydicom.dcmread(original)
        assert b"SECRET" not in raw.read_bytes()
        assert output.PatientName == "ANONYMOUS"
        assert output.PatientIdentityRemoved == "YES"
        assert output.PatientID != source.PatientID
        assert output.PatientBirthDate == ""
        assert output.SeriesInstanceUID != source.SeriesInstanceUID
        assert output.StudyInstanceUID != source.StudyInstanceUID
        assert output.FrameOfReferenceUID != source.FrameOfReferenceUID
        assert output.SOPInstanceUID != source.SOPInstanceUID
        assert output.SOPClassUID == source.SOPClassUID
        assert output.PixelData == source.PixelData
        np.testing.assert_array_equal(output.pixel_array, source.pixel_array)
        assert output.ImagePositionPatient == source.ImagePositionPatient
        assert output.PixelSpacing == source.PixelSpacing
        assert output.RescaleIntercept == source.RescaleIntercept
        assert output.NumberOfFrames == 2
        assert output.file_meta.TransferSyntaxUID == source.file_meta.TransferSyntaxUID
        assert output.file_meta.MediaStorageSOPInstanceUID == output.SOPInstanceUID
        assert output.preamble == b"\0" * 128
        assert "SourceApplicationEntityTitle" not in output.file_meta
        assert "OriginalAttributesSequence" not in output and "IconImageSequence" not in output
        assert all(not element.tag.is_private for element in output.iterall())
    assert len({str(ds.PatientID) for ds in datasets}) == 1
    assert len({str(ds.SeriesInstanceUID) for ds in datasets}) == 1
    assert len({str(ds.StudyInstanceUID) for ds in datasets}) == 1
    assert len({str(ds.FrameOfReferenceUID) for ds in datasets}) == 1
    for ds in datasets:
        assert ds.ReferencedImageSequence[0].ReferencedSOPInstanceUID == datasets[1].SOPInstanceUID
        assert ds.ReferencedImageSequence[0].ReferencedSOPClassUID == CTImageStorage
    assert [path.read_bytes() for path in paths] == originals


@pytest.mark.parametrize("entry", ["series", "tab"])
@pytest.mark.parametrize("encoding", ["explicit", "implicit", "rle"])
def test_anonymous_pet_reopens_with_calibration_and_without_device_labels(tmp_path, entry, encoding):
    from test_pet_2d import _pet_dataset
    from voxplane.core.dicom_loader import DicomLoader
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.series_export import export_sources
    from voxplane.ui.controller.export_controller import copy_dicom_series

    ds = _pet_dataset(units="CNTS")
    ds.RescaleType = "PRIVATE-123"
    unit, mapping = Dataset(), Dataset()
    unit.CodeValue, unit.CodingSchemeDesignator, unit.CodeMeaning = "g/mL{SUVbw}", "UCUM", "PRIVATE"
    mapping.LUTLabel, mapping.LUTExplanation = "PRIVATE-456", "PRIVATE NAME"
    mapping.RealWorldValueSlope, mapping.RealWorldValueIntercept = 0.005, 0.25
    mapping.RealWorldValueFirstValueMapped, mapping.RealWorldValueLastValueMapped = 0, 65535
    mapping.MeasurementUnitsCodeSequence = [unit]
    ds.RealWorldValueMappingSequence = [mapping]
    if encoding == "rle":
        ds.compress(RLELossless, generate_instance_uid=False)
    elif encoding == "implicit":
        from pydicom.uid import ImplicitVRLittleEndian
        ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
    inputs, output = tmp_path / "inputs", tmp_path / "output"
    inputs.mkdir()
    output.mkdir()
    source = inputs / "source.dcm"
    ds.save_as(source, enforce_file_format=True)
    original = source.read_bytes()
    series, = list(DicomFolderScanner().scan(inputs))[-1].series
    if entry == "series":
        request = ExportRequest.from_sources(export_sources(series.instances), output, "dicom", True)
        result = export_series(request).directory
    else:
        result, count = copy_dicom_series([series], output, anonymous=True)
        assert count == 1
    reopened, = list(DicomFolderScanner().scan(result))[-1].series
    path = reopened.instances[0].path
    assert source.read_bytes() == original
    assert b"PRIVATE" not in path.read_bytes()
    clean = pydicom.dcmread(path)
    assert clean.PatientIdentityRemoved == "YES"
    assert clean.PatientID != ds.PatientID
    assert clean.PixelData == ds.PixelData
    assert clean.file_meta.TransferSyntaxUID == ds.file_meta.TransferSyntaxUID
    assert clean.RescaleType.startswith("ANON_UNIT_")
    assert clean.RealWorldValueMappingSequence[0].LUTLabel.startswith("LUT_")
    loader = DicomLoader()
    for file in (source, path):
        header, pixels = loader.read_frame(file)
        view = loader.load_dataset(header, None, False, modality_pixels=pixels)
        assert view.pixel_value_meta.unit == "SUVbw"
        np.testing.assert_allclose(view.modality_pixel, [[.25, 5.25], [10.25, 15.25]], rtol=1e-6)


def test_identified_dicom_is_exact_copy_and_exports_never_overwrite(tmp_path):
    series = make_series(tmp_path, 2)
    paths = tuple(i.path for i in series.instances)
    request = ExportRequest(paths, tmp_path / "out", anonymous=False)
    first, second = export_series(request), export_series(request)
    assert first.directory != second.directory
    for folder in (first.directory, second.directory):
        assert [p.read_bytes() for p in sorted(folder.iterdir())] == [p.read_bytes() for p in paths]


@pytest.mark.parametrize("kind", ["gray", "inverted", "rgb", "palette", "rle"])
@pytest.mark.parametrize("anonymous", [True, False])
def test_png_exports_every_frame_at_original_resolution(tmp_path, kind, anonymous):
    path = tmp_path / "input.dcm"
    ds = make_dicom(path)
    ds.Rows, ds.Columns = 16, 32
    ds.RescaleSlope, ds.RescaleIntercept = 2, -64
    ds.WindowCenter, ds.WindowWidth = 192, 512
    ramp = np.tile(np.arange(32, dtype=np.uint16) * 8, (16, 1))
    if kind == "rgb":
        ds.SamplesPerPixel, ds.PlanarConfiguration = 3, 0
        ds.PhotometricInterpretation = "RGB"
        ds.BitsAllocated = ds.BitsStored = 8
        ds.HighBit = 7
        pixels = np.zeros((2, 16, 32, 3), dtype=np.uint8)
        pixels[0, :, :, 0] = 255
        pixels[1, :, :, 1] = 255
    else:
        pixels = np.stack([ramp, np.full_like(ramp, 128)])
        if kind == "inverted":
            ds.PhotometricInterpretation = "MONOCHROME1"
        elif kind == "palette":
            ds.PhotometricInterpretation = "PALETTE COLOR"
            for channel in ("Red", "Green", "Blue"):
                setattr(ds, channel + "PaletteColorLookupTableDescriptor", [256, 0, 16])
                lut = np.arange(256, dtype=np.uint16) * 257 if channel == "Red" else np.zeros(256, dtype=np.uint16)
                setattr(ds, channel + "PaletteColorLookupTableData", lut.tobytes())
    ds.PixelData = pixels.tobytes()
    if kind == "rle":
        ds.compress(RLELossless)
    ds.save_as(path, enforce_file_format=True)
    original = path.read_bytes()
    progress = []
    result = export_series(ExportRequest((path,), tmp_path / "out", "png", anonymous),
                           progress=lambda done, total: progress.append((done, total)))
    files = sorted(result.directory.glob("*.png"))
    assert result.file_count == len(files) == 2
    assert progress[-1] == (2, 2)
    images = [QImage(str(p)) for p in files]
    for image in images:
        assert (image.width(), image.height()) == (32, 16)
        assert ("PatientName" not in image.textKeys()) if anonymous else image.text("PatientName") == str(ds.PatientName)
    # Literal window reference: (2 * stored - 64 - (-64)) / 512 * 255.
    # Checking each channel of every pixel catches replayed/blank later frames.
    gray_row = [0, 7, 15, 23, 31, 39, 47, 55, 63, 71, 79, 87, 95, 103,
                111, 119, 127, 135, 143, 151, 159, 167, 175, 183, 191, 199,
                207, 215, 223, 231, 239, 247]
    inverted_row = [255, 247, 239, 231, 223, 215, 207, 199, 191, 183, 175,
                    167, 159, 151, 143, 135, 127, 119, 111, 103, 95, 87,
                    79, 71, 63, 55, 47, 39, 31, 23, 15, 7]
    for frame, image in enumerate(images):
        for y in range(16):
            for x in range(32):
                if kind == "rgb":
                    expected = (255, 0, 0, 255) if frame == 0 else (0, 255, 0, 255)
                elif kind == "palette":
                    expected = (x * 8 if frame == 0 else 128, 0, 0, 255)
                else:
                    row = inverted_row if kind == "inverted" else gray_row
                    value = row[x] if frame == 0 else 127
                    expected = (value, value, value, 255)
                assert image.pixelColor(x, y).getRgb() == expected, (kind, frame, x, y)
    assert path.read_bytes() == original


def test_per_frame_windows_do_not_modify_dataset():
    ds = Dataset()
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.WindowCenter, ds.WindowWidth = 50, 100
    group = Dataset()
    voi = Dataset()
    voi.WindowCenter, voi.WindowWidth = 100, 200
    group.FrameVOILUTSequence = [voi]
    ds.PerFrameFunctionalGroupsSequence = [group]
    image = frame_image(np.array([[50]], dtype=np.uint16), ds)
    assert 62 <= image.pixelColor(0, 0).red() <= 64
    assert ds.WindowCenter == 50 and ds.WindowWidth == 100


def test_full_range_review_maps_current_finite_samples_and_inverts_only_valid_pixels():
    from voxplane.core.export_images import full_range_review_image

    pixels = np.array([[-.5, -.25, 0, np.nan, np.inf]])
    for inverted, expected in ((False, [0, 128, 255, 0, 0]), (True, [255, 127, 0, 0, 0])):
        image = full_range_review_image(pixels, inverted=inverted)
        assert [image.pixelColor(x, 0).red() for x in range(5)] == expected
    constant = full_range_review_image(np.full((2, 2), 5), inverted=True)
    assert all(constant.pixelColor(x, y).red() == 255 for x in range(2) for y in range(2))


@pytest.mark.parametrize("format", ["png", "dicom"])
def test_burned_in_late_instance_blocks_anonymous_export(tmp_path, format):
    series = make_series(tmp_path, 2)
    ds = pydicom.dcmread(series.instances[-1].path)
    ds.BurnedInAnnotation = "YES"
    ds.save_as(series.instances[-1].path, enforce_file_format=True)
    root = tmp_path / "out"
    with pytest.raises(ExportError, match="烧录"):
        export_series(ExportRequest(tuple(i.path for i in series.instances), root, format))
    assert not root.exists()


@pytest.mark.parametrize("encoding", ["explicit", "implicit", "rle"])
@pytest.mark.parametrize("tag, vr, value, warning", [
    (0x00280301, "CS", "YES", "烧录"),
    (0x00280302, "CS", "YES", "可识别"),
    (0x60080102, "US", 15, "叠加层"),
])
def test_anonymous_png_checks_risk_after_pixel_data_on_second_file(tmp_path, encoding, tag, vr, value, warning):
    from basic_images import append_element

    paths = (tmp_path / "first.dcm", tmp_path / "second.dcm")
    make_dicom(paths[0])
    ds = make_dicom(paths[1], 2, implicit=encoding == "implicit")
    if encoding == "rle":
        ds.compress(RLELossless)
        ds.save_as(paths[1], enforce_file_format=True)
    append_element(paths[1], tag, vr, value)
    assert tag in pydicom.dcmread(paths[1])
    assert tag not in pydicom.dcmread(paths[1], stop_before_pixels=True)
    root = tmp_path / "out"
    with pytest.raises(ExportError, match=warning):
        export_series(ExportRequest(paths, root, "png"))
    assert not root.exists()
    assert export_series(ExportRequest(paths, root, "png", anonymous=False)).frame_count == 4


@pytest.mark.parametrize("entry", ["png", "dicom", "tab"])
@pytest.mark.parametrize("trailing", [False, True])
def test_duplicate_annotation_cannot_clear_a_warning(tmp_path, entry, trailing):
    from basic_images import append_element
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.ui.controller.export_controller import copy_dicom_series

    path = tmp_path / "source.dcm"
    ds = make_dicom(path)
    ds.BurnedInAnnotation = "YES"
    ds.save_as(path, enforce_file_format=True)
    before = path.read_bytes()
    append_element(path, 0x00280301, "CS", "NO")
    if not trailing:
        # Both declarations precede Pixel Data. A complete dcmread alone loses the first one.
        at = before.index(b"\xe0\x7f\x10\x00OW")
        path.write_bytes(before[:at] + path.read_bytes()[len(before):] + before[at:])
    assert pydicom.dcmread(path).BurnedInAnnotation == "NO"
    original = path.read_bytes()
    root = tmp_path / "out"
    root.mkdir()
    series, = list(DicomFolderScanner().scan_files([path], folder=tmp_path))[-1].series
    with pytest.raises(ExportError, match="匿名导出已停止"):
        if entry == "tab":
            copy_dicom_series([series], root, anonymous=True)
        else:
            export_series(ExportRequest((path,), root, entry))
    assert not list(root.iterdir()) and path.read_bytes() == original


@pytest.mark.parametrize("encoding", ["explicit", "implicit", "rle", "deflated"])
@pytest.mark.parametrize("entry", ["png", "dicom"])
def test_stray_item_delimiter_must_not_hide_late_pixel_warnings(tmp_path, encoding, entry):
    from struct import pack
    import zlib
    from basic_images import append_element
    from pydicom.uid import DeflatedExplicitVRLittleEndian

    path = tmp_path / "source.dcm"
    ds = make_dicom(path, implicit=encoding == "implicit")
    if encoding == "rle":
        ds.compress(RLELossless)
    elif encoding == "deflated":
        ds.file_meta.TransferSyntaxUID = DeflatedExplicitVRLittleEndian
    ds.save_as(path, enforce_file_format=True)
    clean = path.read_bytes()
    append_element(path, 0x00280301, "CS", "YES")
    tail = pack("<HHI", 0xFFFE, 0xE00D, 0) + path.read_bytes()[len(clean):]
    if encoding == "deflated":
        # The stray delimiter must be inside the compressed dataset.
        start = 132 + 12 + pydicom.dcmread(path).file_meta.FileMetaInformationGroupLength
        body = zlib.decompress(clean[start:], -zlib.MAX_WBITS)
        compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        payload = compressor.compress(body + tail) + compressor.flush()
        path.write_bytes(clean[:start] + payload + bytes(len(payload) % 2))
    else:
        path.write_bytes(clean + tail)
    original = path.read_bytes()
    assert "BurnedInAnnotation" not in pydicom.dcmread(path)
    root = tmp_path / "out"
    with pytest.raises(ExportError, match="匿名导出已停止"):
        export_series(ExportRequest((path,), root, entry))
    assert not root.exists() and path.read_bytes() == original


@pytest.mark.parametrize("entry", ["png", "dicom"])
@pytest.mark.parametrize("trailing", [False, True])
def test_deflated_anonymous_export_checks_end_of_physical_stream(tmp_path, entry, trailing):
    from basic_images import append_element
    from pydicom.uid import DeflatedExplicitVRLittleEndian

    path = tmp_path / "source.dcm"
    ds = make_dicom(path)
    ds.BurnedInAnnotation = "NO"
    pixels = ds.pixel_array.copy()
    pixels[1, 11, 29] = 2047
    ds.PixelData = pixels.tobytes()
    ds.file_meta.TransferSyntaxUID = DeflatedExplicitVRLittleEndian
    ds.save_as(path, enforce_file_format=True)
    root = tmp_path / "out"
    if trailing:
        # zlib.decompress discards bytes following the compressed stream.
        append_element(path, 0x00280302, "CS", "YES")
        assert "RecognizableVisualFeatures" not in pydicom.dcmread(path)
        with pytest.raises(ExportError, match="匿名导出已停止"):
            export_series(ExportRequest((path,), root, entry))
        assert not root.exists()
        return
    result = export_series(ExportRequest((path,), root, entry))
    assert result.frame_count == 2
    if entry == "dicom":
        output = pydicom.dcmread(next(result.directory.glob("*.dcm")))
        assert output.PatientIdentityRemoved == "YES"
        np.testing.assert_array_equal(output.pixel_array, pixels)
    else:
        ordinary = export_series(ExportRequest((path,), root, "png", anonymous=False))
        for folder in (result.directory, ordinary.directory):
            first, second = (QImage(str(p)) for p in sorted(folder.glob("*.png")))
            assert first.pixelColor(29, 11).red() == 0 and second.pixelColor(29, 11).red() == 255


@pytest.mark.parametrize("entry", ["png", "dicom", "tab"])
@pytest.mark.parametrize("case", ["multiple", "nested"])
def test_anonymous_export_never_copies_unchecked_pixel_data(tmp_path, entry, case):
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.ui.controller.export_controller import copy_dicom_series

    path = tmp_path / "source.dcm"
    ds = make_dicom(path)
    if case == "multiple":
        ds.BurnedInAnnotation = ["YES\x00", "NO"]
    else:
        ds.BurnedInAnnotation = "NO"
        ref = Dataset()
        ref.ReferencedSOPClassUID = CTImageStorage
        ref.ReferencedSOPInstanceUID = "2.25.7128"
        ref.BurnedInAnnotation = "YES"
        ref.add_new(0x7FE00010, "OB", b"SYNTHETIC_PIXELS")
        ds.SourceImageSequence = [ref]
    ds.save_as(path, enforce_file_format=True)
    original = path.read_bytes()
    root = tmp_path / "out"
    root.mkdir()
    if case == "nested" and entry == "png":
        # PNG contains only the checked top-level samples.
        assert export_series(ExportRequest((path,), root, entry)).frame_count == 2
        return
    series, = list(DicomFolderScanner().scan_files([path], folder=tmp_path))[-1].series
    with pytest.raises(ExportError, match="烧录" if case == "multiple" else "像素字段"):
        if entry == "tab":
            copy_dicom_series([series], root, anonymous=True)
        else:
            export_series(ExportRequest((path,), root, entry))
    assert not list(root.iterdir()) and path.read_bytes() == original


@pytest.mark.parametrize("tag", [0x00280301, 0x00280302])
@pytest.mark.parametrize("entry", ["png", "dicom"])
def test_mistyped_pixel_privacy_flag_stops_anonymous_export(tmp_path, tag, entry):
    from basic_images import append_element

    path = tmp_path / "source.dcm"
    make_dicom(path)
    append_element(path, tag, "OB", b"YES\x00")
    assert pydicom.dcmread(path)[tag].VR == "OB"
    root = tmp_path / "out"
    with pytest.raises(ExportError, match="匿名导出已停止"):
        export_series(ExportRequest((path,), root, entry))
    assert not root.exists()


@pytest.mark.parametrize("encoding", ["explicit", "implicit", "rle"])
def test_anonymous_png_accepts_trailing_padding_and_retains_pixels(tmp_path, encoding):
    from basic_images import append_element

    path = tmp_path / "source.dcm"
    ds = make_dicom(path, implicit=encoding == "implicit")
    pixels = ds.pixel_array.copy()
    pixels[0, 9, 23] = 2047
    ds.PixelData = pixels.tobytes()
    if encoding == "rle":
        ds.compress(RLELossless)
    ds.save_as(path, enforce_file_format=True)
    append_element(path, 0xFFFCFFFC, "OB", bytes(131072))
    result = export_series(ExportRequest((path,), tmp_path / "out", "png"))
    first, second = (QImage(str(p)) for p in sorted(result.directory.glob("*.png")))
    assert first.pixelColor(23, 9).red() == 255 and second.pixelColor(23, 9).red() == 0


@pytest.mark.parametrize("compressed", [False, True])
def test_anonymous_header_skips_large_pixel_values_and_reads_late_flags(tmp_path, compressed):
    from io import BytesIO
    from basic_images import append_element
    from voxplane.core.series_export import _anonymous_dataset

    class Reader(BytesIO):
        bytes_read = 0

        def read(self, size=-1):
            self.bytes_read += size
            assert 0 <= size < 65536
            return super().read(size)

    path = tmp_path / "source.dcm"
    ds = make_dicom(path)
    ds.Rows = ds.Columns = 256
    ds.PixelData = np.random.default_rng(5).integers(4096, size=(2, 256, 256), dtype="<u2").tobytes()
    if compressed:
        ds.compress(RLELossless)
    ds.save_as(path, enforce_file_format=True)
    append_element(path, 0x00280302, "CS", "NO")
    append_element(path, 0xFFFCFFFC, "OB", bytes(131072))
    reader = Reader(path.read_bytes())
    header = _anonymous_dataset(reader, full=False)
    assert header.RecognizableVisualFeatures == "NO"
    assert "PixelData" not in header and "DataSetTrailingPadding" not in header
    assert reader.bytes_read < 65536 < reader.tell()


def test_untrusted_error_text_never_becomes_anonymous_export_feedback(tmp_path, monkeypatch):
    from voxplane.i18n import message

    path = tmp_path / "source.dcm"
    make_dicom(path)

    def bad_header(*args, **kwargs):
        raise ValueError(str(message("text.0141")) + " PRIVATE SOURCE")

    monkeypatch.setattr(pydicom.filereader, "read_partial", bad_header)
    with pytest.raises(ExportError) as error:
        export_series(ExportRequest((path,), tmp_path / "out"))
    assert "PRIVATE SOURCE" not in str(error.value)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("entry", ["dicom", "png", "tab"])
@pytest.mark.parametrize("implicit", [False, True])
def test_late_embedded_overlay_without_allocated_bits_blocks_entire_export(tmp_path, entry, implicit):
    from pydicom.uid import ImplicitVRLittleEndian
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.ui.controller.export_controller import copy_dicom_series

    series = make_series(tmp_path, 2)
    paths = tuple(i.path for i in series.instances)
    ds = pydicom.dcmread(paths[-1])
    if implicit:
        ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
    ds.add_new((0x601E, 0x0102), "US", 15)
    raw = np.frombuffer(ds.PixelData, dtype="<u2").copy()
    raw[:64] |= np.unpackbits(np.frombuffer(b"TESTONLY", dtype=np.uint8)).astype("<u2") << 15
    ds.PixelData = raw.tobytes()
    ds.save_as(paths[-1], enforce_file_format=True)
    sources = [p.read_bytes() for p in paths]
    root = tmp_path / "out"
    root.mkdir()
    series, = next(DicomFolderScanner().scan_files(paths, folder=tmp_path, can_publish=lambda: False)).series
    with pytest.raises(ValueError, match="叠加层"):
        if entry == "tab":
            copy_dicom_series([series], root, anonymous=True)
        else:
            export_series(ExportRequest(paths, root, entry))
    assert not list(root.iterdir())
    assert sources == [p.read_bytes() for p in paths]


def test_cancel_and_decode_failure_remove_partial_outputs(tmp_path, monkeypatch):
    series = make_series(tmp_path, 2)
    request = ExportRequest(tuple(i.path for i in series.instances), tmp_path / "out", "png")
    cancel = Event()
    with pytest.raises(ExportCancelled):
        export_series(request, cancel=cancel, progress=lambda done, _: cancel.set() if done == 1 else None)
    assert not list(request.directory.iterdir())
    from voxplane.core import series_export
    real_image = series_export.frame_image
    calls = []
    def failing_image(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise ValueError("SECRET-PATIENT/path/decoder error")
        return real_image(*args, **kwargs)
    monkeypatch.setattr(series_export, "frame_image", failing_image)
    with pytest.raises(ExportError) as error:
        export_series(request)
    assert "SECRET" not in str(error.value)
    assert not list(request.directory.iterdir())


def test_invalid_destination_and_missing_source_are_reported(tmp_path):
    source = tmp_path / "input.dcm"
    make_dicom(source)
    root = tmp_path / "out"
    root.write_text("existing file")
    with pytest.raises(ExportError, match="目录"):
        export_series(ExportRequest((source,), root))
    assert root.read_text() == "existing file"
    with pytest.raises(ExportError, match="读取"):
        export_series(ExportRequest((tmp_path / "missing.dcm",), tmp_path / "unused"))
    assert not (tmp_path / "unused").exists()


def test_export_directory_persists_validates_and_resets(qt_app, tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text('{"scale":{"enabled":false}}')
    settings = SettingsController(path=settings_path)
    assert Path(settings.exportDirectory).is_absolute()
    assert settings.exportDirectory == settings.defaultExportDirectory
    custom = tmp_path / "中文 导出"
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(custom))
    settings.chooseExportDirectory()
    assert SettingsController(path=settings_path).exportDirectory == str(custom)
    before = settings_path.read_bytes()
    for value in (42, "relative/path", str(settings_path), "bad\x00path"):
        assert not settings.setValue("export", "directory", value)
        assert settings_path.read_bytes() == before
    assert settings.resetSection("export")
    assert settings.exportDirectory == settings.defaultExportDirectory
    assert settings.section("scale")["enabled"] is False


def test_background_export_locks_anonymous_and_snapshots_selected_series(qt_app, tmp_path):
    series = make_series(tmp_path, 2)
    settings = SettingsController(path=False)
    settings.setValue("export", "directory", str(tmp_path / "out"))
    controller = SeriesExportController(catalog_for(series, tmp_path), settings)
    try:
        controller.openSeries(series.series_instance_uid, True)
        controller.startExport("dicom", False)
        assert controller.busy
        controller.openSeries("missing", False)
        controller.startExport("png", False)
        wait_until(lambda: not controller.busy)
        assert controller.anonymousLocked
        output = Path(controller.outputDirectory)
        assert not controller.isError
        assert len(list(output.glob("*.dcm"))) == 2
        assert all(pydicom.dcmread(p).PatientIdentityRemoved == "YES" for p in output.iterdir())
        controller.closeDialog()
        controller.startExport("png", False)
        assert not controller.busy
    finally:
        controller.shutdown()


def test_changed_source_is_refused_after_dialog_confirmation(qt_app, tmp_path):
    series = make_series(tmp_path, 2)
    settings = SettingsController(path=False)
    destination = tmp_path / "out"
    settings.setValue("export", "directory", str(destination))
    controller = SeriesExportController(catalog_for(series, tmp_path), settings)
    try:
        controller.openSeries(series.series_instance_uid, False)
        path = series.instances[-1].path
        changed = pydicom.dcmread(path)
        changed.PatientName = "DIFFERENT^PATIENT"
        changed.save_as(path, enforce_file_format=True)
        controller.startExport("dicom", False)
        wait_until(lambda: not controller.busy)
        assert "重新导入" in controller.message and "DIFFERENT" not in controller.message
        assert controller.isError
        assert not controller.outputDirectory and not destination.exists()
        controller.closeDialog()
        controller.openSeries(series.series_instance_uid, False)
        assert not controller.isError and not controller.message
    finally:
        controller.shutdown()


@pytest.mark.parametrize("dimension", ["stack", "kernel"])
@pytest.mark.parametrize("with_time", [False, True])
def test_anonymous_enhanced_ct_preserves_frame_groups(tmp_path, dimension, with_time):
    from test_enhanced_ct import enhanced_ct_dataset, item, save_and_scan
    from voxplane.core.dicom_scanner import DicomFolderScanner

    dataset = enhanced_ct_dataset()
    if dimension == "kernel":
        del dataset.SharedFunctionalGroupsSequence[0].CTReconstructionSequence
    for index, group in enumerate(dataset.PerFrameFunctionalGroupsSequence):
        content = group.FrameContentSequence[0]
        half = index // 3
        if not with_time:
            content.TemporalPositionIndex = 1
            content.DimensionIndexValues = [int(content.InStackPositionNumber), 1]
        if dimension == "stack":
            content.StackID = ["SECRET-SMITH", "SECRET-JONES"][half]
        else:
            group.CTReconstructionSequence = [item(ConvolutionKernel=[["B30", "B70"][half], "SECRET-SMITH"])]
    source, before = save_and_scan(tmp_path, dataset)
    def frame_groups(snapshot):
        return sorted(sorted(i.frame_index for i in series.instances) for series in snapshot.series)
    expected = [[0, 1, 2], [3, 4, 5]]
    assert frame_groups(before) == expected
    exported = export_series(ExportRequest((source,), tmp_path / "out"))
    after = list(DicomFolderScanner().scan(exported.directory))[-1]
    assert frame_groups(after) == expected
    path = next(exported.directory.glob("*.dcm"))
    assert b"SECRET" not in path.read_bytes()
    frames = pydicom.dcmread(path).PerFrameFunctionalGroupsSequence
    if dimension == "kernel":
        kernels = [frame.CTReconstructionSequence[0].ConvolutionKernel for frame in frames]
        assert [list(kernel)[0] for kernel in kernels] == ["B30"] * 3 + ["B70"] * 3
        assert all(len(kernel) == 2 for kernel in kernels)
        assert len({kernel[1] for kernel in kernels}) == 1
    else:
        stacks = [frame.FrameContentSequence[0].StackID for frame in frames]
        assert stacks[0] != stacks[-1] and stacks == [stacks[0]] * 3 + [stacks[-1]] * 3


def test_anonymous_nested_codes_and_technical_fields_rebuild_safe_values(tmp_path):
    from test_enhanced_mr import item
    paths = []
    standard_context = "1.2.840.10008.6.1.918"
    # A plausible numeric suffix on the DICOM root is insufficient.
    unknown_context = "1.2.840.10008.6.1.999999"
    for index in (1, 2):
        path = tmp_path / f"source-{index}.dcm"
        ds = make_dicom(path, index)
        ds.StackID = "SECRET-SMITH"
        ds.ConvolutionKernel = ["B30", "SECRET-SMITH", "SECRET-JONES", "B30", "SECRET-SMITH"]
        ds.AnatomicRegionSequence = [item(CodeValue="39607008", CodingSchemeDesignator="SCT",
            CodeMeaning="SECRET NAME", ContextUID="1.2.840.10008.6.1.2")]
        ds.RealWorldValueMappingSequence = [item(MeasurementUnitsCodeSequence=[
            item(CodeValue="mm", CodingSchemeDesignator="UCUM", CodeMeaning="SECRET^NAME",
                 CodingSchemeVersion="SECRET", ContextUID=standard_context),
            item(CodeValue="SECRET-LOCAL", CodingSchemeDesignator="99SECRET", CodeMeaning="SECRET^NAME",
                 ContextUID=unknown_context),
            item(LongCodeValue="SECRET IN A LONG VALUE", CodingSchemeDesignator="SCT", CodeMeaning="SECRET"),
            item(URNCodeValue="urn:example:SECRET", CodeMeaning="SECRET"),
        ])]
        ds.save_as(path, enforce_file_format=True)
        paths.append(path)
    output = export_series(ExportRequest(tuple(paths), tmp_path / "output"))
    mapped = []
    for path in sorted(output.directory.glob("*.dcm")):
        assert b"SECRET" not in path.read_bytes()
        clean = pydicom.dcmread(path)
        units = clean.RealWorldValueMappingSequence[0].MeasurementUnitsCodeSequence
        assert (units[0].CodingSchemeDesignator, units[0].CodeValue, units[0].CodeMeaning) == ("UCUM", "mm", "mm")
        assert units[0].ContextUID == standard_context
        assert units[1].ContextUID != unknown_context
        assert clean.AnatomicRegionSequence[0].CodeMeaning.lower().startswith("lung")
        assert clean.AnatomicRegionSequence[0].ContextUID == "1.2.840.10008.6.1.2"
        kernels = clean.ConvolutionKernel
        assert len(kernels) == 5 and kernels[0] == kernels[3] == "B30"
        assert kernels[1] == kernels[4] and kernels[1] != kernels[2]
        mapped.append((clean.StackID, tuple(kernels), units[1].ContextUID))
    assert mapped[0] == mapped[1]
