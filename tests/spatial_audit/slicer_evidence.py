"""Require numerical evidence before explaining a Slicer reader difference."""

from contextlib import ExitStack
import json
import numpy as np
import pydicom

from .grid import corners
from .pet_reference import uniform_pet_reference


def _same(a, b, tol=1e-6):
    return a.shape == b.shape and np.allclose(a, b, atol=tol, rtol=0)


def _world_error(data, expected, shape):
    """Bound every center, including departures from the fitted plane within each slice."""
    if not {"world_planes", "world_residual_mm", "world_samples"} <= set(data.keys()):
        return None
    measured = data["world_planes"]
    residual = float(data["world_residual_mm"])
    if (measured.shape != expected.shape or expected.shape != (shape[0], 3, 3)
            or data["world_samples"] != np.prod(shape) or not 0 <= residual <= .001):
        return None
    error = float(np.max(np.abs((measured - expected) @ corners(shape[1:])))) + residual
    return error if error <= .001 else None


def _same_grid(a, b, shape):
    return _same(a, b, .001) and np.max(np.abs((a - b) @ corners(shape))) <= .001


def _pet_interpolation(groups, data, transform):
    if transform != "vtkMRMLGridTransformNode" or len(groups) != 1:
        return None
    (name, volume), = groups.items()
    if not {"frame_pixels", "frame_planes", "affine"} <= set(volume.keys()):
        return None
    pixels, source = data["pixels"], volume["frame_pixels"]
    if pixels.shape != source.shape or not _same_grid(data["affine"], volume["affine"], pixels.shape):
        return None
    valid = np.isfinite(source)
    error = _world_error(data, volume["frame_planes"], source.shape)
    if error is None or not valid.any() or not np.allclose(
            pixels[valid], source[valid], rtol=1e-6, atol=1e-4):
        return None
    # Slicer keeps the native activity samples and applies a grid transform.
    # Independently sample those world planes at VoxPlane's regular centers.
    expected, centers, order, deviation = uniform_pet_reference(
        np.where(valid, pixels, np.nan), data["world_planes"])
    grid = volume["affine"]
    targets = grid[:3, 3] + np.arange(len(order))[:, None] * grid[:3, 0]
    if (deviation <= 1e-8 or not np.array_equal(order, np.arange(len(order)))
            or not _same(centers, targets, .001)):
        return None
    regular = volume["source_pixels"]
    if regular.shape != expected.shape or not np.allclose(
            regular, expected, rtol=1e-6, atol=1e-4, equal_nan=True):
        return None
    return dict(status="definition_difference", group=name,
                reason="Slicer keeps native PET planes with a grid transform; VoxPlane samples regular centers",
                verified_voxels=int(valid.sum()), geometry_max_error_mm=error,
                source_grid_deviation_mm=deviation,
                intensity_max_error=float(np.max(np.abs(pixels[valid] - source[valid]))),
                resampled_max_error=float(np.nanmax(np.abs(regular - expected))),
                suv_slicer="not_verified: scalar DICOM plugin provides source values only")


def _explained(case, manifest, groups, data, transform):
    """Test alternate interpretations of the synthetic source, never case names."""
    actual, affine = data["pixels"], data["affine"]
    extra = {}
    spec = manifest["case"]
    if manifest.get("real") or not (spec.get("mono1") or spec.get("per_frame_scale")):
        return None
    phases = spec["phases"]
    if len(groups) != phases:
        return None
    with np.load(case / "truth.npz") as truth:
        grid = truth["affine"]
        pixels = [truth[f"pixels{p}"] for p in range(phases)]
        observed = set()
        for name, group in groups.items():
            sources = json.loads((case / name / "sources.json").read_text())
            phase = sources[0]["phase"]
            if (phase in observed or not _same_grid(grid, group["affine"], pixels[phase].shape)
                    or not _same(pixels[phase], group["pixels"])
                    or not _same(pixels[phase], group["source_pixels"])):
                return None
            observed.add(phase)
        if observed != set(range(phases)):
            return None

        # Use the first encoded frame's transform, independent of its physical z.
        source = manifest["sources"][0]
        ds = pydicom.dcmread(case / source["path"])
        if spec["mono1"] and spec["signed"] and phases == 1 and not transform:
            expected = (-1.0 - truth["stored"].astype(float)) * float(ds.RescaleSlope) + float(ds.RescaleIntercept)
            reason = "Values match signed MONOCHROME1 complementation before rescaling"
        elif spec["enhanced"] and spec["per_frame_scale"] and not transform:
            lut = ds.PerFrameFunctionalGroupsSequence[0].PixelValueTransformationSequence[0]
            expected = ds.pixel_array.astype(float) * float(lut.RescaleSlope) + float(lut.RescaleIntercept)
            if phases == 1:
                order = np.argsort([s["z"] for s in manifest["sources"]])
                expected = expected[order]
                reason = "All values match the first encoded frame's slope and intercept"
            else:
                # The observed reader fallback stacks encoded frames on an identity grid.
                grid[:3, 3] += source["z"] * grid[:3, 0]
                grid[:3, :3] = np.eye(3)[:, ::-1]
                reason = "One stack in encoded order with unit spacing and the first frame's rescale"
        elif phases > 1 and not spec["enhanced"] and transform == "vtkMRMLGridTransformNode":
            expected = np.stack(pixels, axis=1).reshape(-1, *pixels[0].shape[1:])
            planes = np.repeat(grid[None, :3, 1:], len(expected), axis=0)
            planes[:, :, 2] += (np.arange(len(expected)) // phases)[:, None] * grid[:3, 0]
            error = _world_error(data, planes, expected.shape)
            if error is None:
                return None
            extra["geometry_max_error_mm"] = error
            grid[:3, 0] *= (len(pixels[0]) - 1) / (len(expected) - 1)
            reason = "One interleaved stack with a grid transform matching the original phase positions"
        else:
            return None
        if not _same(actual, expected) or not _same_grid(affine, grid, actual.shape):
            return None
        return dict(status="definition_difference", reason=reason, groups=sorted(groups),
                    verified_voxels=int(actual.size), verified_phases=phases, **extra)


def _probe_mpr(group_dir, volume, slicer, item, planes):
    """Compare only like-for-like, untransformed scalar volumes in patient space."""
    path = group_dir / "plane-samples.npz"
    if not path.is_file():
        return dict(status="blocked", reason="Missing MPR sample points")
    if item["padding_voxels"]:
        return dict(mpr_status="excluded_padding")
    if not _same(volume["pixels"], volume["source_pixels"], .0001):
        return dict(mpr_status="excluded_display_conversion")
    with np.load(path) as samples:
        keys = {f"{p['plane']}_{p['roll']}": p for p in planes}
        expected_keys = {k + suffix for k in keys for suffix in ("_points", "_values")}
        if not keys or len(keys) != len(planes) or set(samples) != expected_keys:
            return dict(status="blocked", reason="Incomplete MPR plane inventory")
        count = 0
        maximum = 0.
        for key, plane in keys.items():
            probe = f"{group_dir.name}_{key}_values"
            if probe not in slicer:
                return dict(status="blocked", reason="Missing Slicer MPR samples")
            size = plane["valid"] + plane["invalid"]
            expected, actual = samples[key + "_values"], slicer[probe]
            points = samples[key + "_points"]
            if (points.shape != (size, 3) or not np.isfinite(points).all()
                    or expected.shape != (size,) or actual.shape != (size,)):
                return dict(status="blocked", reason="Incomplete MPR samples")
            valid = np.isfinite(expected)
            if (not valid.any() or valid.sum() != plane["valid"] or not np.array_equal(valid, np.isfinite(actual))
                    or np.isinf(actual).any() or np.isinf(expected).any()
                    or not np.allclose(expected[valid], actual[valid], atol=.0001, rtol=2e-7)):
                return dict(status="mismatch", reason=f"Patient-space interpolation differs on {key}")
            maximum = max(maximum, float(np.max(np.abs(expected[valid] - actual[valid]))))
            count += int(valid.sum())
        return dict(mpr_status="pass", mpr_planes=len(keys), mpr_valid=count, mpr_max_error=maximum)


def _matches(volume, affine, pixels):
    if pixels.ndim != 3 or not pixels.size:
        return None
    if "affine" in volume:
        delta = volume["affine"] - affine
        scope = "volume"
    elif "frame_planes" in volume:
        # No through-plane reconstruction is claimed. Check both axes and
        # the physical origin of every frame in the reader's display order.
        planes = volume["frame_planes"]
        if planes.shape != (len(pixels), 3, 3):
            return None
        expected = np.repeat(affine[None, :3, 1:], len(pixels), axis=0)
        expected[:, :, 2] += np.arange(len(pixels))[:, None] * affine[:3, 0]
        delta = planes - expected
        scope = "single_plane" if len(pixels) == 1 else "individual_frames"
    elif "plane_affine" in volume and len(pixels) == 1:
        delta = (volume["plane_affine"] - affine)[:, 1:]
        scope = "single_plane"
    else:
        return None
    if not np.all(np.abs(delta) <= .001):
        return None
    shape = pixels.shape if scope == "volume" else pixels.shape[1:]
    error = float(np.max(np.abs(delta @ corners(shape))))
    if error > .001:
        return None
    expected = volume["source_pixels"]
    if expected.shape != pixels.shape:
        return None
    valid = np.isfinite(expected)
    if not valid.any():
        return dict(status="blocked", reason="No valid voxels to compare")
    left, right = expected[valid], pixels[valid]
    same = np.allclose(left, right, atol=1e-4, rtol=1e-6)
    result = dict(status="pass" if same else "mismatch", geometry_scope=scope,
                  geometry_max_error_mm=error,
                  valid_voxels=int(valid.sum()), padding_voxels=int((~valid).sum()),
                  padding_policy="VoxPlane NaN excluded; Slicer retains numeric padding")
    if np.isfinite(right).all():
        result["intensity_max_error"] = float(np.max(np.abs(left - right)))
    if not same:
        result["reason"] = "Source intensity mismatch"
    return result


def _compare_one(case, manifest, groups, loaded, data, probes):
    pixels, affine = data["pixels"], data["affine"]
    if affine.shape != (4, 4) or not np.isfinite(affine).all():
        return dict(status="blocked", reason="Invalid Slicer geometry")
    matches = {}
    if not loaded["transform"]:
        for name, volume in groups.items():
            result = _matches(volume, affine, pixels)
            if result is not None:
                matches[name] = result
    equal = [name for name, item in matches.items() if item["status"] == "pass"]
    if len(equal) == 1:
        name, = equal
        item = matches[name]
        if name in probes:
            item.update(_probe_mpr(case / name, groups[name], data, item, probes[name]))
        if manifest["case"].get("modality") == "PT" or case.name == "petct-2":
            item["suv_slicer"] = "not_verified: scalar DICOM plugin provides source values only"
        return dict(group=name, **item)
    evidence = (_pet_interpolation(groups, data, loaded["transform"]) if manifest.get("real")
                else _explained(case, manifest, groups, data, loaded["transform"]))
    if evidence:
        return evidence
    if len(matches) == 1:
        name, = matches
        return dict(group=name, **matches[name])
    if len(groups) == 1:
        volume, = groups.values()
        if not any(key in volume for key in ("affine", "plane_affine", "frame_planes")):
            return dict(status="blocked", reason="No verified patient-space mapping for these frames",
                        stored_frame_values_equal=bool(np.array_equal(volume["pixels"], pixels)))
    return dict(status="mismatch", reason="Unexplained frame grouping, transform or physical grid",
                slicer_shape=list(pixels.shape), transform=loaded["transform"])


def compare_images(case, manifest, slicer):
    results = []
    with ExitStack() as files:
        groups = {p.parent.name: files.enter_context(np.load(p))
                  for p in sorted(case.glob("group-*/voxplane.npz"))}
        product = json.loads((case / "voxplane-result.json").read_text())
        declared = product.get("volumes", product.get("groups", []))
        count = declared if isinstance(declared, int) else len(declared)
        if product["status"] != "pass" or not groups or count != len(groups):
            return [dict(status="blocked", reason="Missing or unsuccessful source audit")]
        probes = {}
        if not manifest.get("real"):
            probes = {f"group-{v['phase']}": v["planes"] for v in declared}
            if set(probes) != set(groups) or len(probes) != manifest["case"]["phases"]:
                return [dict(status="blocked", reason="Missing synthetic phase evidence")]
            # A non-finite sample can be excluded only where the independent
            # phantom marks padding. Lost source values must fail the check.
            with np.load(case / "truth.npz") as truth:
                for v in declared:
                    phase = v["phase"]
                    source = groups[f"group-{phase}"]["source_pixels"]
                    if not np.array_equal(source, truth[f"pixels{phase}"], equal_nan=True):
                        return [dict(status="mismatch", reason="Source values differ from the phantom")]
        covered = []
        for n, loaded in enumerate(slicer["dicom"]):
            if loaded["status"] != "loaded":
                item = dict(status="blocked", reason=loaded.get("reason", "Slicer load failed"))
            else:
                with np.load(case / f"slicer-dicom-{n}.npz") as data:
                    item = _compare_one(case, manifest, groups, loaded, data, probes)
                    if item.get("mpr_status") == "pass" and not slicer.get("probe_mpr"):
                        item = dict(status="blocked", reason="Missing Slicer interpolation record")
            results.append(dict(slicer_volume=n, **item))
            if item["status"] in ("pass", "definition_difference"):
                covered.extend(item["groups"] if "groups" in item else [item["group"]])
        if all(item["status"] in ("pass", "definition_difference") for item in results):
            if sorted(covered) != sorted(groups):
                results.append(dict(status="blocked", reason="Missing or repeated VoxPlane group"))
    return results
