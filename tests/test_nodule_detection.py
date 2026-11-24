"""Verify LPS boxes and real pretrained RetinaNet inference when installed."""
import json
import os
import subprocess

import numpy as np
import pytest

from voxplane.core.nodule_detection import validate_candidates
from voxplane.core.nrrd_exchange import write_nrrd
from voxplane.infrastructure import nodule_detection_bridge as bridge


def document(*candidates):
    return dict(protocol=1, model=bridge.MODEL, coordinate_system="LPS", units="mm",
                candidates=list(candidates))


def test_clips_and_projects_oblique_box_using_all_corners():
    s = np.sqrt(.5)
    affine = np.array([[s, -s, 0, -41], [s, s, 0, 22], [0, 0, -2, 55], [0, 0, 0, 1]])
    shape = (10, 12, 15)
    candidate = bridge.patient_candidate(np.array([-1., 2., 3., 4., 6., 5.]), .81, affine, affine, shape)
    np.testing.assert_allclose(candidate["box_lps_mm"],
                               [-41-6.5*s, 22+1.5*s, 45, -41+2*s, 22+10*s, 49])
    np.testing.assert_allclose(candidate["center_lps_mm"], [-41-2.25*s, 22+5.75*s, 47])
    assert validate_candidates(document(candidate), affine, shape) == [candidate]
    assert bridge.patient_candidate(np.array([12., 0., 0., 14., 3., 3.]), .1, affine, affine, shape) is None


@pytest.mark.parametrize("field,value", [
    ("score", 1.01), ("score", "0.1"), ("score", float("nan")),
    ("center_lps_mm", [2, 2, 1.9]), ("box_lps_mm", [1, 1, 3, 3, 3, 1]),
    ("box_lps_mm", [-20, 1, 1, 24, 3, 3]),
])
def test_rejects_invalid_candidate(field, value):
    item = dict(score=.8, center_lps_mm=[2, 2, 2], box_lps_mm=[1, 1, 1, 3, 3, 3])
    item[field] = value
    with pytest.raises(ValueError):
        validate_candidates(document(item), np.eye(4), (8, 12, 16))


def test_rejects_wrong_frame_and_accepts_empty_result():
    assert validate_candidates(document(), np.eye(4), (8, 12, 16)) == []
    with pytest.raises(ValueError):
        validate_candidates({**document(), "coordinate_system": "RAS"}, np.eye(4), (8, 12, 16))


@pytest.mark.skipif(not all(os.environ.get(k) for k in ("VOXPLANE_NODULE_PYTHON", "VOXPLANE_NODULE_BUNDLE")),
                    reason="External MONAI runtime and local bundle required")
def test_pretrained_detector_localizes_sphere_in_oblique_resampled_sliding_volume(tmp_path):
    k, j, i = np.ogrid[:103, :51, :60]
    spacing = np.array([1.4, 1.0, .9])
    center = np.array([79, 29, 21])
    squared_radius = sum(((v - c) * step) ** 2 for v, c, step in zip((k, j, i), center, spacing))
    pixels = np.where(squared_radius < 6**2, 50, -850).astype(np.float32)
    c, s = np.cos(.37), np.sin(.37)
    affine = np.eye(4)
    affine[:3, :3] = np.array([[0, -s, c], [0, c, s], [-1, 0, 0]]) * spacing
    affine[:3, 3] = [-80, -100, 18]
    write_nrrd(tmp_path / "source.nrrd", pixels, affine)
    (tmp_path / "request.json").write_text(json.dumps(dict(bundle=os.environ["VOXPLANE_NODULE_BUNDLE"],
                                                           device="cpu")), encoding="utf-8")
    subprocess.run([os.environ["VOXPLANE_NODULE_PYTHON"], bridge.__file__, "run", str(tmp_path)],
                   check=True, timeout=180)
    result = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert result["sliding_window"] and result["infer_patch_size_voxels"][2] == 96
    assert result["checkpoint_sha256"] == bridge.WEIGHTS_SHA256
    assert result["bundle_version"] == "0.6.10"
    candidates = validate_candidates(result, affine, pixels.shape)
    expected = (affine @ [*center, 1])[:3]
    assert candidates and candidates[0]["score"] > .2
    assert np.linalg.norm(expected - candidates[0]["center_lps_mm"]) < 2.0


def test_prepare_pixels_fills_only_exchange_copy_and_rejects_invalid_ct():
    from types import SimpleNamespace
    from voxplane.core.nodule_detection import prepare_detection_pixels

    source = np.full((4, 7, 6), 49.5, np.float32)
    volume = SimpleNamespace(modality_pixels=source, geometry=SimpleNamespace(voxel_to_patient=np.eye(4)),
                             pixel_value_meta=SimpleNamespace(unit="HU"))
    assert prepare_detection_pixels(volume, "CT") is source
    source[:, :, 0] = np.nan
    filled = prepare_detection_pixels(volume, "CT")
    assert np.isnan(source[:, :, 0]).all()
    assert (filled[:, :, 0] == -1024).all()
    np.testing.assert_array_equal(filled[:, :, 1:], source[:, :, 1:])
    with pytest.raises(ValueError):
        prepare_detection_pixels(volume, "MR")
    volume.pixel_value_meta.unit = "SUV"
    with pytest.raises(ValueError):
        prepare_detection_pixels(volume, "CT")
    volume.pixel_value_meta.unit = "HU"
    volume.geometry.voxel_to_patient[1, 0] = .5
    with pytest.raises(ValueError):
        prepare_detection_pixels(volume, "CT")
    volume.geometry.voxel_to_patient[1, 0] = 0
    source[2, 3, 4] = np.inf
    with pytest.raises(ValueError):
        prepare_detection_pixels(volume, "CT")
    source[:] = np.nan
    with pytest.raises(ValueError):
        prepare_detection_pixels(volume, "CT")
