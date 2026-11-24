import csv
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from test_local_segmentation import ct
from voxplane.core import ct_radiomics as api
from voxplane.core.nrrd_exchange import read_nrrd
from voxplane.core.segmentation_masks import mask_record
from voxplane.infrastructure import radiomics_bridge as bridge


def phantom():
    volume = ct()
    pixels = np.full(volume.modality_pixels.shape, np.nan, dtype=np.float32)
    # Four alternating x planes in two equally populated HU bins.
    pixels[2:5, 1:4, 3:7] = [-25, 0, -25, 0]
    volume = replace(volume, modality_pixels=pixels, fingerprint="reference-source")
    mask = np.isfinite(pixels)
    record, _ = mask_record(volume, mask, (0, 0, 0), phase=0, name="=test ROI")
    return volume, record


def prepare(folder, volume, record):
    return api.prepare_inputs(folder, volume, record, modality="CT", phase=0)


def test_mask_crop_retains_original_patient_positions_and_hu(tmp_path):
    volume, record = phantom()
    meta = prepare(tmp_path, volume, record)
    image, affine, _ = read_nrrd(tmp_path / "source.nrrd")
    mask, other, _ = read_nrrd(tmp_path / "mask.nrrd")
    np.testing.assert_allclose(affine, other)
    np.testing.assert_allclose(affine @ [1, 1, 1, 1],
                               volume.geometry.voxel_to_patient @ [2, 1, 3, 1])
    assert set(np.unique(mask)) == {0, 1}
    assert np.isfinite(image).all()
    np.testing.assert_array_equal(image[mask == 1], volume.modality_pixels[np.isfinite(volume.modality_pixels)])
    assert meta['phase'] == 0 and meta['voxel_count'] == 36


@pytest.mark.parametrize("change", ["series", "phase", "kind", "affine", "offset", "padding", "flat", "empty", "unit", "fingerprint"])
def test_invalid_or_unmatched_selection_rejected(tmp_path, change):
    volume, record = phantom()
    if change == "series":
        record["series"] = "another"
    elif change == "phase":
        record["phase"] = None
    elif change == "kind":
        record["kind"] = "voi"
    elif change == "affine":
        record["mask_affine"] = np.eye(4)
    elif change == "offset":
        record["mask_offset"] = (2.9, 1, 3)
    elif change == "padding":
        volume.modality_pixels[2, 1, 3] = np.nan
    elif change == "flat":
        record["mask"][1:] = False
    elif change == "empty":
        record["mask"][:] = False
    elif change == "unit":
        volume.pixel_value_meta = replace(volume.pixel_value_meta, unit="OD")
    elif change == "fingerprint":
        record["automatic_segmentation"] = {"source_fingerprint": "another"}
    with pytest.raises(ValueError):
        prepare(tmp_path, volume, record)


@pytest.fixture
def radiomics_python():
    python = os.environ.get("VOXPLANE_RADIOMICS_PYTHON")
    if not python:
        pytest.importorskip("radiomics", reason="Set VOXPLANE_RADIOMICS_PYTHON to the managed interpreter")
        python = sys.executable
    return python


def test_real_pyradiomics_native_grid_reference_and_csv(tmp_path, radiomics_python):
    volume, record = phantom()
    source = prepare(tmp_path, volume, record)
    subprocess.run([radiomics_python, bridge.__file__, str(tmp_path)], check=True, timeout=120)
    result = api.read_result(tmp_path, source)
    features = {row["name"]: row["value"] for row in result["features"]}
    assert features["original_shape_VoxelVolume"] == pytest.approx(36 * 2.5 * .7 * .8)
    assert features["original_firstorder_Mean"] == pytest.approx(-12.5)
    assert features["original_firstorder_Variance"] == pytest.approx(156.25)
    assert features["original_firstorder_Entropy"] == pytest.approx(1)
    # 9 of the 13 undirected unit-offset directions change x and thus change bin.
    assert features["original_glcm_Contrast"] == pytest.approx(9 / 13)
    assert result["engine"] == "PyRadiomics" and result["version"]
    path = tmp_path / "features.csv"
    api.export_csv(path, result)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(features)
    assert rows[0]["segmentation_name"] == "'=test ROI"
    assert rows[0]["source_fingerprint"] == "reference-source"
    with pytest.raises(ValueError):
        api.read_result(tmp_path, {**source, "run_id": "stale"})


def test_result_requires_complete_finite_features_and_same_run(tmp_path):
    volume, record = phantom()
    source = prepare(tmp_path, volume, record)
    doc = {
        "protocol": 1, "engine": "PyRadiomics", "version": "3.1.0", "preset": bridge.PRESET,
        "completed_at": "2026-11-24T00:00:00Z", "numpy_version": "1.26.4", "simpleitk_version": "2.5.2",
        "run_id": source["run_id"],
        "features": {f"original_{group}_{name}": 1.5 for group, features in bridge.FEATURES.items()
                     for name in features},
    }
    path = tmp_path / "result.json"
    path.write_text(json.dumps(doc))
    assert len(api.read_result(tmp_path, source)["features"]) == 14
    for invalid in (
        {"run_id": "stale"},
        {"features": {}},
        {"features": {**doc["features"], "original_glcm_Contrast": float("nan")}},
        {"features": {**doc["features"], "original_firstorder_Mean": True}},
    ):
        path.write_text(json.dumps({**doc, **invalid}))
        with pytest.raises(ValueError):
            api.read_result(tmp_path, source)

@pytest.mark.parametrize("case", ["lung1", "lung2"])
def test_upstream_reference_lung_ct(tmp_path, radiomics_python, case):
    """Compare our crop, label and HU handling to the upstream whole-image reference."""
    from test_mpr_reslicer import _volume
    from voxplane.model import PixelValueMeta

    source_dir = os.environ.get("VOXPLANE_PYRADIOMICS_REFERENCE_DATA")
    if not source_dir:
        pytest.skip("Set VOXPLANE_PYRADIOMICS_REFERENCE_DATA to the upstream data directory")
    data = Path(source_dir)
    image, affine, _ = read_nrrd(data / f"{case}_image.nrrd")
    label, mask_affine, _ = read_nrrd(data / f"{case}_label.nrrd")
    np.testing.assert_allclose(mask_affine, affine)
    spacing = np.linalg.norm(affine[:3, :3], axis=0)
    directions = affine[:3, :3] / spacing
    volume = replace(_volume(image, origin=tuple(affine[:3, 3]), slice_direction=tuple(directions[:, 0]),
                             column_direction=tuple(directions[:, 1]), row_direction=tuple(directions[:, 2]),
                             slice_spacing=spacing[0], row_spacing=spacing[1], column_spacing=spacing[2]),
                     pixel_value_meta=PixelValueMeta(unit="HU"), fingerprint=case)
    record, _ = mask_record(volume, label == 1, (0, 0, 0), name=case)
    provenance = api.prepare_inputs(tmp_path, volume, record, modality="CT")
    subprocess.run([radiomics_python, bridge.__file__, str(tmp_path)], check=True, timeout=120)
    expected = {}
    for group in bridge.FEATURES:
        with (data / "baseline" / f"baseline_{group}.csv").open() as stream:
            expected.update({row["featureName"]: float(row[case]) for row in csv.DictReader(stream)
                             if row["featureName"].startswith("original_")})
    for feature in api.read_result(tmp_path, provenance)["features"]:
        assert feature["value"] == pytest.approx(expected[feature["name"]], rel=1e-6), feature["name"]
