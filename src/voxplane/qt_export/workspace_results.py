"""Versioned allowlisted results table and independent region verification."""
import csv
import io
import math
import re

import numpy as np

from voxplane.i18n import message
from voxplane.core.render_cancellation import render_cancellation, check_render_cancelled
from voxplane.ui.workspace_results import evaluate_region, mask_source, region_metrics


METRICS = ("length_mm", "angle_deg", "width_mm", "height_mm", "area_mm2", "perimeter_mm",
           "volume_cm3", "pixel_count", "mean", "std", "minimum", "maximum", "threshold",
           "score", "estimate_ml")
COLUMNS = ("schema", "study", "series", "result_id", "revision", "type", "view", "slice",
           "frame", "phase", "algorithm", "version", "region_id", "mask_revision",
           "review", "unit", *METRICS)
# Retain the multiplier of material maps. Never pass arbitrary DICOM text to CSV.
UNITS = {"HU", "HU_MOD", "mg/mL", "mg/ml", "mg/cm3", "ml/100ml/s", "Z_EFF", "ED", "EDW",
         "10^-2MGML", "10^-2 Z_EFF", "10^-2ED", "10^-3EDW", "10^-1 PCT",
         "10*23/ml", "{ratio}", "[hnsf'U]", "[arb'U]", "SUV", "SUVbw", "SUVlbm", "SUVbsa", "Bq/ml", "Bq/mL", "kBq/ml", "kBq/mL",
         "BQML", "CNTS", "counts", "%", "mm", "ms", "s", "1/s", "mm²/s", "Source", "a.u.", "AU"}
VIEWS = {"stack", "axial", "coronal", "sagittal", "fusion", "mip", "ct", "pet", "3D"}


def feature_units():
    from isotome_ai.radiomics_bridge import FEATURES
    return {f"original_{group}_{key}": unit for group, batch in FEATURES.items() for key, unit in batch.items()}


def numeric(value):
    if value is None:
        return ""
    if isinstance(value, (int, float, np.integer, np.floating)) and math.isfinite(value):
        return value  # csv.writer keeps round-trip float precision.
    raise ValueError(message("inventory.changed"))


def version(value):
    return value if isinstance(value, str) and re.fullmatch(r"(?:v?\d{1,3}(?:\.\d{1,3}){1,3}|[0-9a-f]{40})", value) else ""


def research_provenance(row):
    """Keep saved model labels and other free text out of both anonymous formats."""
    engine = {"radiomics": "PyRadiomics", "nodules": "MONAI", "renalCysts": "TotalSegmentator"}.get(
        row["type"], "VoxPlane")
    return engine, version(row.get("version"))


def research_csv(rows):
    """One row per object. No UID, object name, paths, credentials or user text."""
    from voxplane.ui.workspace_results import result_id
    units = feature_units()
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow((*COLUMNS, *units))
    for r in rows:
        kind = r["type"]
        engine, release = research_provenance(r)
        if r["status"] != "ready" or any(r["feature_units"].get(k) != units.get(k) or k not in units
                                         for k in r["features"]):
            raise ValueError(message("inventory.changed"))
        mask = result_id("segmentation", r["_mask_id"]) if r["_mask_id"] else ""
        frame_index = r.get("_frame_index")
        writer.writerow(("voxplane.results.v1", r["study"], r["series"], r["result_id"], r["revision"], kind,
                         r["view"] if r["view"] in VIEWS else "", numeric(r["slice"]),
                         frame_index + 1 if frame_index is not None else "", numeric(r["phase"]),
                         engine, release, r["result_id"] if kind == "voi" else mask,
                         r.get("mask_revision", ""), "accepted" if r.get("review") == "accepted" else "",
                         r["unit"] if r["unit"] in UNITS else "", *(numeric(r.get(k)) for k in METRICS),
                         *(numeric(r["features"].get(k)) for k in units)))
    return stream.getvalue().encode("utf-8-sig")


def _region_reference(volume, evaluation):
    """Use the largest occupied native plane and preserve its physical aspect."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    local = int(np.argmax(evaluation.mask.sum(axis=(1, 2))))
    k, y, x = map(int, evaluation.offset)
    pixels = volume.modality_pixels[k + local].astype(np.float64)
    mask = evaluation.mask[local]
    lo, hi = np.nanpercentile(pixels, [1, 99])
    gray = np.nan_to_num((pixels - lo) * 255 / max(1., hi - lo)).clip(0, 255).astype(np.uint8)
    rgb = np.repeat(gray[:, :, None], 3, axis=2)
    crop = rgb[y:y + mask.shape[0], x:x + mask.shape[1]]
    crop[mask] = crop[mask] * .5 + np.array([20., 116., 110.])
    h, w = gray.shape
    image = QImage(rgb.data, w, h, rgb.strides[0], QImage.Format_RGB888).copy()
    aspect = w * volume.geometry.column_spacing / (h * volume.geometry.row_spacing)
    return image.scaled(max(1, round(1024 * min(1, aspect))), max(1, round(1024 * min(1, 1/aspect))),
                        Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def verify_volumes(rows, catalog, cancelled, include_images):
    """Compare selected statistics with the original grid before publishing."""
    from voxplane.core.volume_manager import VolumeManager
    volumes = VolumeManager(maximum_cache_bytes=256 * 1024**2)
    images = []
    with render_cancellation(cancelled):
        for row in rows:
            check_render_cancelled()
            if not row.get("_record"):
                continue
            record = row["_record"]
            series = catalog.get_series(row["_series_uid"])
            volume = volumes.get_or_build(series, row["_phase_identifier"])
            if row["_volume_fingerprint"] and volume.fingerprint != row["_volume_fingerprint"]:
                raise ValueError(message("inventory.changed"))
            volume = volume.in_unit(record["unit"])
            result = evaluate_region(volume, record)
            if any(row["_mask_source"].get(k) != v for k, v in mask_source(result.mask, result.offset).items()):
                raise ValueError(message("inventory.changed"))
            if row["type"] != "radiomics" and any(
                    row.get(k) != v for k, v in region_metrics(result).items()):
                raise ValueError(message("inventory.changed"))
            if include_images:
                images.append((row["id"] + " · " + row["kind"], _region_reference(volume, result)))
    return images
