"""Golden contract tests backed by /contracts/geometry_and_quant_v1.json and slice_v1.schema.json."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pydicom
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian
import pytest

from isotome_core.dicom_scanner import DicomFolderScanner
from isotome_core.errors import IsotomeValueError
from isotome_core.model.dicom_types import PixelSpacing
from isotome_core.nrrd_exchange import ExchangeLimits, read_nrrd, write_nrrd
from isotome_core.ramp_fwhm import compute_ramp_fwhm
from isotome_core.sampling import (
    CurvedGeometry,
    MipConfig,
    PlanarGeometry,
    PlanePose,
    SampledPlane,
    UnreferencedGeometry,
    ijk_to_kji_affine,
    kji_to_ijk_affine,
    patient_to_pixel_point,
    pixel_to_patient_point,
    reslice_cpr,
    reslice_plane,
)

ROOT = Path(__file__).resolve().parents[1]
# Check the versioned copy in this checkout even when another Isotome
# branch happens to be present in a neighbour directory.
CONTRACTS_DIR = ROOT / "contracts"
GOLDEN = json.loads((CONTRACTS_DIR / "geometry_and_quant_v1.json").read_text(encoding="utf-8"))
SLICE_SCHEMA = json.loads((CONTRACTS_DIR / "slice_v1.schema.json").read_text(encoding="utf-8"))


def test_host_grayscale_matches_shared_display_examples():
    from voxplane.core.dicom_loader import DicomLoader
    from voxplane.core.mr import automatic_mr_window
    from voxplane.model import WindowLevel

    mr = GOLDEN["mr_auto_window_case"]
    expected = mr["expected_window"]
    for size in mr["square_sizes"]:
        raster = np.resize(mr["alternating_columns"], size) + np.arange(size)[:, None] % mr["row_offset_period"]
        assert automatic_mr_window(raster) == WindowLevel(expected["wl"], expected["ww"])
    case = GOLDEN["slice_voi_lut_case"]
    source = case["header"]["metadata"]["voiLut"]
    values = np.asarray(case["modality_values"], dtype="<f4").reshape(1, -1)
    dataset = pydicom.Dataset()
    dataset.Modality = "DX"
    table = pydicom.Dataset()
    table.add_new(0x00283002, "SS", [len(source["values"]), source["first"], 8])
    table.add_new(0x00283006, "US", source["values"])
    dataset.VOILUTSequence = [table]
    for polarity, key in (("MONOCHROME2", "expected_gray"), ("MONOCHROME1", "expected_monochrome1")):
        dataset.PhotometricInterpretation = polarity
        frame = DicomLoader().load_dataset(dataset, None, False, modality_pixels=values)
        np.testing.assert_array_equal(frame.image[0], case[key])
        np.testing.assert_array_equal(frame.modality_pixel, values)


def test_contracts_json_schema_declares_three_geometry_variants() -> None:
    variants = SLICE_SCHEMA["properties"]["geometry"]["oneOf"]
    refs = [entry["$ref"] for entry in variants]
    assert refs == [
        "#/$defs/planarGeometry",
        "#/$defs/curvedGeometry",
        "#/$defs/unreferencedGeometry",
    ]
    assert SLICE_SCHEMA["$defs"]["curvedGeometry"]["properties"]["pixelToPatient"]["type"] == "null"
    assert SLICE_SCHEMA["$defs"]["unreferencedGeometry"]["properties"]["pixelToPatient"]["type"] == "null"


def test_absolute_pixel_center_mapping_and_kji_ijk_conversion() -> None:
    case = GOLDEN["affine_pixel_center_case"]
    pixel_to_patient = np.eye(4, dtype=np.float64)
    pixel_to_patient[:3, 0] = np.asarray(case["col_direction_lps"]) * case["col_spacing_mm"]
    pixel_to_patient[:3, 1] = np.asarray(case["row_direction_lps"]) * case["row_spacing_mm"]
    pixel_to_patient[:3, 2] = np.asarray(case["normal_direction_lps"])
    pixel_to_patient[:3, 3] = np.asarray(case["origin_lps_mm"])
    patient_to_pixel = np.linalg.inv(pixel_to_patient)

    mapped = pixel_to_patient_point(pixel_to_patient, case["pixel_col"], case["pixel_row"])
    assert mapped == pytest.approx(tuple(case["expected_lps_mm"]), abs=case["tolerance_mm"])
    roundtrip = patient_to_pixel_point(patient_to_pixel, mapped)
    assert roundtrip == pytest.approx((case["pixel_col"], case["pixel_row"]), abs=1e-9)

    # Anisotropic + oblique + flipped KJI <-> IJK conversion preserves translation & swapped axes
    angle = 0.42
    rot = np.array([
        [math.cos(angle), -math.sin(angle), 0.0],
        [math.sin(angle), math.cos(angle), 0.0],
        [0.0, 0.0, -1.0],
    ])
    spacings_kji = np.array([2.5, 0.9, 0.4])
    affine_kji = np.eye(4, dtype=np.float64)
    affine_kji[:3, :3] = rot * spacings_kji[None, :]
    affine_kji[:3, 3] = np.array([10.0, 20.0, 30.0])

    affine_ijk = kji_to_ijk_affine(affine_kji)
    np.testing.assert_allclose(affine_ijk[:3, 0], affine_kji[:3, 2])
    np.testing.assert_allclose(affine_ijk[:3, 1], affine_kji[:3, 1])
    np.testing.assert_allclose(affine_ijk[:3, 2], affine_kji[:3, 0])
    np.testing.assert_allclose(affine_ijk[:3, 3], affine_kji[:3, 3])
    np.testing.assert_allclose(ijk_to_kji_affine(affine_ijk), affine_kji)


def test_stateless_reslice_plane_and_oblique_anisotropic_geometry() -> None:
    vol = np.zeros((10, 12, 16), dtype=np.float32)
    k_grid, j_grid, i_grid = np.ogrid[:10, :12, :16]
    # Encode exact LPS position linearly in K, J, I -> patient LPS
    affine_kji = np.eye(4, dtype=np.float64)
    affine_kji[:3, 0] = np.array([0.0, 0.0, 2.5])  # k spacing 2.5
    affine_kji[:3, 1] = np.array([0.0, 0.9, 0.0])  # j (row) spacing 0.9
    affine_kji[:3, 2] = np.array([0.4, 0.0, 0.0])  # i (col) spacing 0.4
    affine_kji[:3, 3] = np.array([10.0, 20.0, 30.0])
    # Scalar field = patient_x + 2 * patient_y + 3 * patient_z
    vol[:] = (
        (10.0 + 0.4 * i_grid)
        + 2.0 * (20.0 + 0.9 * j_grid)
        + 3.0 * (30.0 + 2.5 * k_grid)
    )

    pose = PlanePose(
        center_patient=(10.0 + 0.4 * 7.0, 20.0 + 0.9 * 5.0, 30.0 + 2.5 * 4.0),
        row_direction_patient=(0.0, 1.0, 0.0),
        col_direction_patient=(1.0, 0.0, 0.0),
        normal_patient=(0.0, 0.0, 1.0),
        width=5,
        height=5,
        spacing=PixelSpacing(row=0.9, column=0.4),
    )
    sampled = reslice_plane(vol, affine_kji, pose, mip=MipConfig(mode="thin"))
    assert isinstance(sampled.geometry, PlanarGeometry)
    assert sampled.pixels.shape == (5, 5)
    # Check arbitrary pixel (col=4, row=1) LPS mapping matches affine AND scalar linear truth
    lps = pixel_to_patient_point(sampled.geometry.pixel_to_patient, 4, 1)
    expected_val = lps[0] + 2.0 * lps[1] + 3.0 * lps[2]
    assert float(sampled.pixels[1, 4]) == pytest.approx(expected_val, abs=1e-4)
    assert patient_to_pixel_point(sampled.geometry.patient_to_pixel, lps) == pytest.approx((4.0, 1.0), abs=1e-8)


def test_stateless_reslice_cpr_curved_vs_planar_and_unreferenced_variant() -> None:
    vol = np.zeros((24, 30, 32), dtype=np.float32)
    k_grid, j_grid, i_grid = np.ogrid[:24, :30, :32]
    affine_kji = np.eye(4, dtype=np.float64)
    affine_kji[:3, 0] = np.array([0.0, 0.0, 2.0])
    affine_kji[:3, 1] = np.array([0.0, 1.0, 0.0])
    affine_kji[:3, 2] = np.array([0.5, 0.0, 0.0])
    vol[:] = 0.5 * i_grid + 10.0 * j_grid + 100.0 * (2.0 * k_grid)

    # Bent polyline inside the volume bounds
    bent_path = [(4.0, 10.0, 10.0), (10.0, 10.0, 10.0), (10.0, 18.0, 20.0)]
    unfolded = reslice_cpr(
        vol,
        affine_kji,
        bent_path,
        path_id="bent-1",
        path_revision=2,
        step_mm=0.5,
        width_mm=6.0,
    )
    geom = unfolded.geometry
    assert isinstance(geom, CurvedGeometry)
    assert geom.pixel_to_patient is None and geom.patient_to_pixel is None
    assert geom.path_id == "bent-1" and geom.path_revision == 2

    # Check first, middle, last column and off-center row against known LPS linear field
    cols = [0, geom.width // 2, geom.width - 1]
    off_row = 2
    offset_mm = float(geom.offsets_mm[off_row])
    for col in cols:
        p_lps = geom.centers[col] + offset_mm * geom.laterals[col]
        expected_val = float(p_lps[0] + 10.0 * p_lps[1] + 100.0 * p_lps[2])
        assert float(unfolded.pixels[off_row, col]) == pytest.approx(expected_val, abs=1e-2)

    # Orthogonal cross-section returns PlanarGeometry with true 4x4 affine
    section = reslice_cpr(
        vol,
        affine_kji,
        bent_path,
        path_id="bent-1",
        path_revision=2,
        step_mm=0.5,
        width_mm=6.0,
        section_column=geom.width // 2,
    )
    assert isinstance(section.geometry, PlanarGeometry)
    assert section.geometry.pixel_to_patient is not None
    center_lps = pixel_to_patient_point(
        section.geometry.pixel_to_patient,
        (section.geometry.width - 1) / 2.0,
        (section.geometry.height - 1) / 2.0,
    )
    np.testing.assert_allclose(center_lps, geom.centers[geom.width // 2], atol=1e-6)

    # Unreferenced stack geometry has no affine and carries explicit source_frame_id
    stack = SampledPlane(
        pixels=np.zeros((8, 8), dtype=np.float32),
        geometry=UnreferencedGeometry(width=8, height=8, source_frame_id="frame-001"),
    )
    assert isinstance(stack.geometry, UnreferencedGeometry)
    assert stack.geometry.pixel_to_patient is None


def test_ramp_fwhm_gaussian_phantom_golden_and_swapped_spacing_guard() -> None:
    case = GOLDEN["ramp_fwhm_gaussian_phantom"]
    n = case["sample_count"]
    center = (n - 1) / 2.0
    x = np.arange(n, dtype=np.float64) - center
    profile = np.exp(-0.5 * (x / case["sigma_px"]) ** 2) * 1000.0 + 50.0
    roi = np.tile(profile, (case["rows"], 1))

    half_height_res = compute_ramp_fwhm(
        roi,
        case["row_spacing_mm"],
        case["column_spacing_mm"],
        direction="x",
        analysis_method="direct_fft",
    )
    assert half_height_res.analysis_method == "half_height"
    assert half_height_res.fwhm == pytest.approx(
        case["half_height_expected_mm"], abs=case["half_height_tolerance_mm"]
    )

    gaussian_res = compute_ramp_fwhm(
        roi,
        case["row_spacing_mm"],
        case["column_spacing_mm"],
        direction="x",
        analysis_method="gaussian",
    )
    assert gaussian_res.analysis_method == "gaussian"
    assert gaussian_res.fwhm == pytest.approx(
        case["theoretical_fwhm_mm"], abs=case["gaussian_fit_tolerance_mm"]
    )

    # Swapping row_spacing and column_spacing must fail comparison against expected 2.83611 mm
    swapped_res = compute_ramp_fwhm(
        roi,
        case["column_spacing_mm"],
        case["row_spacing_mm"],
        direction="x",
        analysis_method="direct_fft",
    )
    assert swapped_res.fwhm == pytest.approx(
        case["swapped_spacing_half_height_expected_mm"], abs=case["swapped_spacing_tolerance_mm"]
    )


def test_nrrd_exchange_limits_reject_before_allocation_without_partial_files(tmp_path: Path) -> None:
    data = np.ones((2, 3, 4), dtype=np.int16)
    affine = np.eye(4, dtype=np.float64)
    valid_path = tmp_path / "valid.nrrd"
    write_nrrd(valid_path, data, affine)

    # Reject on read when limits are tighter than the file's voxel/byte/header bounds
    with pytest.raises(IsotomeValueError) as exc_voxels:
        read_nrrd(valid_path, limits=ExchangeLimits(max_voxels=12))
    assert exc_voxels.value.code == "nrrd.voxel_limit_exceeded"

    with pytest.raises(IsotomeValueError) as exc_bytes:
        read_nrrd(valid_path, limits=ExchangeLimits(max_uncompressed_bytes=32))
    assert exc_bytes.value.code == "nrrd.byte_limit_exceeded"

    with pytest.raises(IsotomeValueError) as exc_header:
        read_nrrd(valid_path, limits=ExchangeLimits(max_header_bytes=32))
    assert exc_header.value.code == "nrrd.header_limit_exceeded"

    # Write rejection leaves zero output or temp files behind
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    with pytest.raises(IsotomeValueError) as exc_write:
        write_nrrd(out_dir / "blocked.nrrd", data, affine, limits=ExchangeLimits(max_voxels=10))
    assert exc_write.value.code == "nrrd.voxel_limit_exceeded"
    assert list(out_dir.iterdir()) == []


def test_duplicate_sop_instance_uid_conflicts_preserved_regardless_of_order(tmp_path: Path) -> None:
    case = GOLDEN["duplicate_sop_identity_case"]
    paths: list[Path] = []
    for idx, entry in enumerate(case["instances"]):
        file_meta = FileMetaDataset()
        file_meta.MediaStorageSOPClassUID = CTImageStorage
        file_meta.MediaStorageSOPInstanceUID = entry["media_storage_sop_instance_uid"]
        file_meta.TransferSyntaxUID = ExplicitVRLittleEndian

        path = tmp_path / f"slice_{idx}.dcm"
        ds = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
        ds.SOPClassUID = CTImageStorage
        ds.SOPInstanceUID = case["sop_instance_uid"]
        ds.StudyInstanceUID = "2.25.888"
        ds.SeriesInstanceUID = case["series_instance_uid"]
        ds.Modality = "CT"
        ds.Rows = 4
        ds.Columns = 4
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.PixelRepresentation = 1
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.PixelSpacing = [1.0, 1.0]
        ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
        ds.ImagePositionPatient = [0.0, 0.0, entry["slice_location_z_mm"]]
        ds.InstanceNumber = entry["instance_number"]
        ds.PixelData = np.full((4, 4), entry["pixel_value"], dtype=np.int16).tobytes()
        ds.save_as(path, enforce_file_format=False)
        paths.append(path)

    forward = list(DicomFolderScanner().scan_files(paths, folder=tmp_path, can_publish=lambda: False))[-1]
    reverse = list(DicomFolderScanner().scan_files(list(reversed(paths)), folder=tmp_path, can_publish=lambda: False))[-1]
    for result in (forward, reverse):
        assert len(result.series) == 1
        instances = result.series[0].instances
        assert len(instances) == 2
        assert {inst.media_storage_sop_instance_uid for inst in instances} == {
            "2.25.101",
            "2.25.102",
        }
        assert [inst.image_position_patient[2] for inst in instances] == [3.0, 6.0]
