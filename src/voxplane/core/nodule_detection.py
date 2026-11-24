"""Validate an external detector's patient-space results against the active CT."""
from itertools import product

import numpy as np

from .workspace_state import MAX_MASK_VOXELS


def prepare_detection_pixels(volume, modality):
    """Return native HU samples, filling DICOM padding with air only for inference."""
    if modality != "CT" or volume.pixel_value_meta.unit.upper() != "HU":
        raise ValueError("Lung nodule detection requires a CT volume with calibrated HU values")
    pixels = np.asarray(volume.modality_pixels)
    affine = _numbers(volume.geometry.voxel_to_patient, (4, 4))
    if (pixels.ndim != 3 or min(pixels.shape) < 2 or pixels.size > MAX_MASK_VOXELS
            or pixels.dtype.kind not in "iuf" or not np.array_equal(affine[3], [0, 0, 0, 1])):
        raise ValueError("Invalid CT volume for lung nodule detection")
    basis = affine[:3, :3]
    spacing = np.linalg.norm(basis, axis=0)
    if (np.any(spacing <= 0) or not np.isfinite(spacing).all()
            or not np.allclose((basis / spacing).T @ (basis / spacing), np.eye(3), atol=1e-5, rtol=0)):
        raise ValueError("Lung nodule detection requires an orthogonal CT grid")
    if np.isinf(pixels).any():
        raise ValueError("CT volume contains infinite HU values")
    padding = np.isnan(pixels)
    if padding.all():
        raise ValueError("CT volume contains only DICOM padding")
    if padding.any():
        pixels = pixels.copy()
        pixels[padding] = -1024
    return pixels


def _numbers(value, shape):
    values = np.asarray(value)
    if values.shape != shape or values.dtype.kind not in "iuf" or not np.isfinite(values).all():
        raise ValueError("Invalid numeric value in nodule detection result")
    return values.astype(float)


def validate_candidates(result, voxel_to_patient, shape):
    """Return candidates sorted by score, verifying the original (k,j,i) grid."""
    if (not isinstance(result, dict) or result.get("protocol") != 1
            or result.get("model") != "lung_nodule_ct_detection"
            or result.get("coordinate_system") != "LPS" or result.get("units") != "mm"
            or not isinstance(result.get("candidates"), list) or len(result["candidates"]) > 300):
        raise ValueError("Invalid lung nodule detection result")
    matrix = _numbers(voxel_to_patient, (4, 4))
    size = _numbers(shape, (3,))
    if np.any(size < 1) or not np.allclose(matrix[3], [0, 0, 0, 1]):
        raise ValueError("Invalid source volume geometry")
    try:
        inverse = np.linalg.inv(matrix)
    except np.linalg.LinAlgError as exc:
        raise ValueError("Invalid source volume geometry") from exc

    validated = []
    for item in result["candidates"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid nodule candidate")
        score = float(_numbers(item.get("score"), ()))
        bounds = _numbers(item.get("box_lps_mm"), (6,))
        center = _numbers(item.get("center_lps_mm"), (3,))
        low, high = bounds[:3], bounds[3:]
        if (not 0 <= score <= 1 or np.any(high <= low)
                or not np.allclose(center, (low + high) / 2, atol=1e-4, rtol=0)):
            raise ValueError("Invalid nodule box or score")
        # The LPS enclosing box of an oblique detection can extend beyond
        # the CT. Check its actual oriented corners, when supplied.
        points = _numbers(item.get("corners_lps_mm", list(product(*zip(low, high)))), (8, 3))
        # The viewer joins vertices differing by one binary index bit.
        edges = points[[4, 2, 1]] - points[0]
        lengths = np.linalg.norm(edges, axis=1)
        if np.any(lengths <= 0):
            raise ValueError("Degenerate nodule box")
        axes = edges / lengths[:, None]
        expected = points[0] + np.array(list(product((0, 1), repeat=3))) @ edges
        voxels = points @ inverse[:3, :3].T + inverse[:3, 3]
        if (not np.allclose(points, expected, atol=1e-4, rtol=0)
                or not np.allclose(axes @ axes.T, np.eye(3), atol=1e-4, rtol=0)
                or not np.allclose(points.min(axis=0), low, atol=1e-4, rtol=0)
                or not np.allclose(points.max(axis=0), high, atol=1e-4, rtol=0)
                or np.any(voxels < -0.5001) or np.any(voxels > size - 0.4999)):
            raise ValueError("Nodule box does not match source volume geometry")
        validated.append(dict(box_lps_mm=bounds.tolist(), center_lps_mm=center.tolist(),
                              corners_lps_mm=points.tolist(), score=score))
    return sorted(validated, key=lambda item: item["score"], reverse=True)
