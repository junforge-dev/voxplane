"""Versioned data-only snapshots for workspace files and edit history.

Only explicitly registered value types can be restored. Images, QObjects and
render jobs never enter a document. NumPy support is limited to small numeric
transforms and packed boolean editing masks.
"""
from __future__ import annotations
from voxplane.i18n import message as _msg

import base64
from hashlib import sha256
from dataclasses import fields, is_dataclass
from enum import Enum
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import tempfile
import zlib
import types
from typing import Any, Union, get_args, get_origin, get_type_hints

import numpy as np

from voxplane.core.volume_edit_storage import PackedEditMask, decode_bits, use_packed_edits

MAX_DOCUMENT_BYTES = 64 * 1024**2
from isotome_core.utils import MAX_MASK_VOXELS, atomic_write


@lru_cache(maxsize=1)
def _types():
    from voxplane.model import display_mapping, dicom_core, dicom_types, image_geometry, measure, ui_models, volume_models, interaction, dicom_models
    from voxplane.model import mtf, water_qa
    from voxplane.core import volume_view, mpr_voi
    from voxplane.ui.controller.viewport.controller import text_annotation_controller, pet_display_controller
    names = {
        "MtfAxisResult", "MtfSensitivitySample", "MtfSampling", "BeadMtfResult", "RampFwhmResult", "WaterPhantom", "WaterQaSettings", "WaterQaRoi", "WaterQaResult",
        "DisplayMappingIntent", "WindowLevel", "PixelUnitOption", "PixelValueMeta", "PixelSpacing",
        "ImagePoint", "Point", "Offset", "ViewportState", "DisplayStyle",
        "ViewportDisplaySettings", "MprProjectionSettings", "MprProjectionMode",
        "MprFrame", "MprViewRolls", "MprGridSpec", "MprViewGrids",
        "MprGridAnchor", "MprViewAnchors", "MprState", "WindowLevelChange",
        "LengthMeasurement", "AngleMeasurement", "RoiMeasurement", "RoiMetrics",
        "MeasurementKind", "TextAnnotation", "VoiRegion", "VolumeViewState",
        "VolumeDisplayState", "VolumeBlendMode", "PetDisplayState", "MprPlane",
    }
    modules = (mtf, water_qa, display_mapping, dicom_core, dicom_types, image_geometry, measure, ui_models,
               volume_models, interaction, dicom_models, volume_view, mpr_voi,
               text_annotation_controller, pet_display_controller)
    return {name: getattr(module, name) for module in modules for name in names
            if hasattr(module, name)}


def encode(value, *, reserved_mask_bytes=0):
    if not 0 <= reserved_mask_bytes <= MAX_MASK_VOXELS:
        raise ValueError(_msg('text.0123'))
    budget = [MAX_MASK_VOXELS - reserved_mask_bytes]
    packed = []
    result = _encode(value, fingerprint_masks=False, mask_budget=budget, packed_masks=packed)
    # Prefer the old byte-for-byte representation whenever every mask in
    # the document fits in memory fully unpacked.
    if sum(extra for _, extra in packed) > budget[0]:
        for record, _ in packed:
            record["$volumeMask"] = record.pop("$mask")
    return result


def _encode(value, *, fingerprint_masks, mask_budget=None, packed_masks=None):
    descend = lambda child: _encode(child, fingerprint_masks=fingerprint_masks,
                                   mask_budget=mask_budget, packed_masks=packed_masks)
    from voxplane.i18n.messages import Message, JoinedMessage
    if isinstance(value, Message):
        return {"$message": value.key, "args": descend(value.args), "values": descend(value.values)}
    if isinstance(value, JoinedMessage):
        return {"$messageParts": descend(list(value.parts))}
    if isinstance(value, Enum):
        if type(value).__name__ not in _types():
            raise ValueError(_msg('text.0112', value1=type(value).__name__))
        return {"$enum": type(value).__name__, "value": value.value}
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, PackedEditMask):
        if fingerprint_masks:
            return {"$maskDigest": value.stored.digest, "shape": list(value.shape)}
        mask_budget[0] -= value.nbytes
        if mask_budget[0] < 0:
            raise ValueError(_msg('text.0123'))
        record = {"$mask": value.stored.encoded, "shape": list(value.shape)}
        packed_masks.append((record, value.size - value.nbytes))
        return record
    if is_dataclass(value):
        if type(value).__name__ not in _types():
            raise ValueError(_msg('text.0112', value1=type(value).__name__))
        return {"$type": type(value).__name__, "fields": {
            f.name: descend(getattr(value, f.name)) for f in fields(value)}}
    if isinstance(value, tuple):
        return {"$tuple": [descend(v) for v in value]}
    if isinstance(value, list):
        return [descend(v) for v in value]
    if isinstance(value, dict):
        if any(not isinstance(k, str) or k.startswith("$") for k in value):
            raise ValueError(_msg('text.0113'))
        return {k: descend(v) for k, v in value.items()}
    if isinstance(value, np.ndarray):
        if value.dtype == np.bool_:
            if value.size > MAX_MASK_VOXELS:
                raise ValueError(_msg('text.0122'))
            # Match decode's whole-document limit before publishing a file that
            # could not be reopened. Fingerprints must still detect unsaved
            # edits when a workspace has grown beyond this storage limit.
            if mask_budget is not None:
                mask_budget[0] -= value.size
                if mask_budget[0] < 0:
                    raise ValueError(_msg('text.0123'))
            packed = np.packbits(value, axis=None)
            if fingerprint_masks:
                return {"$maskDigest": sha256(packed).hexdigest(), "shape": list(value.shape)}
            return {"$mask": base64.b64encode(zlib.compress(packed)).decode("ascii"),
                    "shape": list(value.shape)}
        if value.size <= 32 and np.issubdtype(value.dtype, np.number) and np.isfinite(value).all():
            return {"$array": value.tolist()}
    raise ValueError(_msg('text.0112', value1=type(value).__name__))


def decode(value, depth=0, *, budget=None, volume_edit=False, retained_budget=None):
    if budget is None:
        budget = [MAX_MASK_VOXELS]
    if depth > 40:
        raise ValueError(_msg('text.0114'))
    def descend(child, *, edit=False):
        return decode(child, depth + 1, budget=budget, volume_edit=edit,
                      retained_budget=retained_budget)
    if isinstance(value, list):
        return [descend(v) for v in value]
    if not isinstance(value, dict):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(_msg('text.0115'))
        return value
    if "$message" in value:
        from voxplane.i18n.messages import Message, builtin
        if (set(value) != {"$message", "args", "values"}
                or not isinstance(value["$message"], str) or value["$message"] not in builtin()["messages"]):
            raise ValueError("Invalid saved message")
        args, named = descend(value["args"]), descend(value["values"])
        if not isinstance(args, tuple) or not isinstance(named, dict):
            raise ValueError("Invalid saved message arguments")
        return Message(value["$message"], *args, **named)
    if "$messageParts" in value:
        from voxplane.i18n.messages import JoinedMessage
        parts = descend(value["$messageParts"])
        if set(value) != {"$messageParts"} or not isinstance(parts, list) or not all(isinstance(p, str) for p in parts):
            raise ValueError("Invalid saved message parts")
        return JoinedMessage(parts)
    if "$type" in value:
        cls = _types().get(value["$type"])
        if cls is None or not is_dataclass(cls) or set(value) != {"$type", "fields"}:
            raise ValueError(_msg('text.0116'))
        payload = value["fields"]
        if cls.__name__ in ("MtfAxisResult", "BeadMtfResult") and isinstance(payload, dict):
            # Older results omitted diagnostics; do not reconstruct withheld numbers.
            defaults = ({"sensitivity": {"$tuple": []}} if cls.__name__ == "MtfAxisResult"
                        else {"notes": {"$tuple": []}, "sensitivity_threshold": None,
                              "sampling": None, "integration_scale": 1.0})
            payload = {**defaults, **payload}
        if cls.__name__ == "MtfSampling" and isinstance(payload, dict):
            payload = {"background_inner_half_size": None, **payload}
        if cls.__name__ == "TextAnnotation" and isinstance(payload, dict) and "follows_default_color" not in payload:
            payload = dict(payload, follows_default_color=False)  # Legacy annotations stored an explicit color.
        if cls.__name__ == "RoiMetrics" and isinstance(payload, dict) and "perimeter_mm" not in payload:
            payload = dict(payload, perimeter_mm=None)  # Read workspaces saved before freehand ROI.
        if cls.__name__ == "RoiMeasurement" and isinstance(payload, dict) and "smooth" not in payload:
            payload = dict(payload, smooth=False)  # Old polygons keep their original metrics and contour.
        if isinstance(payload, dict):
            # 2.5 saved QA settings even for viewports where QA was never used.
            # Preserve old measurements/protocol; only supply newly added fields.
            qa_defaults = {
                "WaterQaSettings": {"noise_diameter_mm": None, "air_diameter_mm": 20.0},
                "WaterQaRoi": {"group": "uniformity"},
                "WaterQaResult": {"detection_issue": "", "noise_percent": None,
                                  "protocol_version": 1},
            }
            payload = {**qa_defaults.get(cls.__name__, {}), **payload}
        if not isinstance(payload, dict) or set(payload) != {f.name for f in fields(cls)}:
            raise ValueError(_msg('text.0117'))
        decoded = {k: descend(v) for k, v in payload.items()}
        hints = _hints(cls)
        if any(not _matches(v, hints[k]) for k, v in decoded.items()):
            raise ValueError(_msg('text.0118'))
        result = cls(**decoded)
        if cls.__name__ == "MprGridSpec":
            # Grids also occur inside navigation, annotations and saved
            # measurement requests. Bound them before any render can allocate.
            from voxplane.core.mpr_sampling import valid_plane_grid
            if not valid_plane_grid(result, allow_cpr=True):
                raise ValueError(_msg('text.0222'))
        if cls.__name__ == "MprState" and result.view_grids is not None:
            # Orthogonal navigation never uses CPR's larger plane budget.
            from voxplane.core.mpr_sampling import valid_plane_grid
            grids = result.view_grids
            if not all(valid_plane_grid(g) for g in (grids.axial, grids.coronal, grids.sagittal)):
                raise ValueError(_msg('text.0222'))
        if cls.__name__ in ('MtfSensitivitySample', 'MtfAxisResult', 'MtfSampling', 'BeadMtfResult'):
            from voxplane.core.analysis_records import validate_mtf_diagnostics
            validate_mtf_diagnostics(result)
        return result
    if "$enum" in value:
        cls = _types().get(value["$enum"])
        if cls is None or not issubclass(cls, Enum) or set(value) != {"$enum", "value"}:
            raise ValueError(_msg('text.0119'))
        return cls(value["value"])
    if "$tuple" in value and set(value) == {"$tuple"}:
        return tuple(descend(v) for v in value["$tuple"])
    if "$array" in value and set(value) == {"$array"}:
        array = np.asarray(value["$array"], dtype=float)
        if array.size > 32 or not np.isfinite(array).all():
            raise ValueError(_msg('text.0120'))
        return array
    if set(value) in ({"$mask", "shape"}, {"$volumeMask", "shape"}):
        packed = "$volumeMask" in value
        shape = value["shape"]
        if (not isinstance(shape, list) or len(shape) != 3
                or any(type(n) is not int or n <= 0 for n in shape)):
            raise ValueError(_msg('text.0121'))
        count = math.prod(shape)
        length = (count + 7) // 8
        required = length if packed else count
        if required > MAX_MASK_VOXELS:
            raise ValueError(_msg('text.0122'))
        budget[0] -= required
        if budget[0] < 0:
            raise ValueError(_msg('text.0123'))
        keep_packed = packed or (volume_edit and use_packed_edits(count))
        if retained_budget is not None:
            # Keep each snapshot's own format limit. Across snapshots count
            # the actual storage, so legacy 3D edits can still fit together.
            retained_budget[0] -= length if keep_packed else count
            if retained_budget[0] < 0:
                raise ValueError(_msg('text.0123'))
        encoded = value["$volumeMask" if packed else "$mask"]
        if not isinstance(encoded, str):
            raise ValueError(_msg('text.0124'))
        try:
            data = decode_bits(encoded, length)
            if keep_packed:
                return PackedEditMask.validated(tuple(shape), data, encoded)
        except (ValueError, zlib.error) as exc:
            raise ValueError(_msg('text.0124')) from exc
        # unpackbits already returned a fresh 0/1 byte for each bit.
        return np.unpackbits(np.frombuffer(data, dtype=np.uint8), count=count).view(np.bool_).reshape(shape)
    if any(k.startswith("$") for k in value):
        raise ValueError(_msg('text.0125'))
    if "bedEnabled" in value and "crop" in value and "bed" in value:
        # A legacy 3D edit is already packed on disk. Charge it at the old
        # full cost above, but do not unpack and recompress it on reopening.
        # A shared crop plane still needs NumPy strides for broadcasting.
        return {k: descend(v, edit=k == "bed" or (k == "crop" and "cropGrid" not in value))
                for k, v in value.items()}
    return {k: descend(v) for k, v in value.items()}


@lru_cache(maxsize=64)
def _hints(cls):
    return get_type_hints(cls)


def _matches(value, hint):
    if hint is Any:
        return True
    origin, args = get_origin(hint), get_args(hint)
    if origin in (Union, types.UnionType):
        return any(_matches(value, part) for part in args)
    if origin is tuple:
        return isinstance(value, tuple) and (
            all(_matches(v, args[0]) for v in value) if len(args) == 2 and args[1] is Ellipsis
            else len(value) == len(args) and all(_matches(v, t) for v, t in zip(value, args)))
    if hint is float:
        return type(value) in (float, int) and math.isfinite(value)
    if hint is str:
        return isinstance(value, str)
    if hint in (int, bool, type(None)):
        return type(value) is hint
    return isinstance(value, hint)


def dumps(value, *, reserved_mask_bytes=0):
    data = json.dumps(encode(value, reserved_mask_bytes=reserved_mask_bytes), ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError(_msg('text.0126'))
    return data


def fingerprint(value):
    """Content signature for change detection, never a restorable document.

    Use the same type/field validation as the portable codec, but hash packed
    masks without compression/base64. Always read their content: identity-based
    memoization would miss in-place edits. Only actual snapshots pay the cost
    of compression; the on-disk representation remains unchanged.
    """
    data = json.dumps(_encode(value, fingerprint_masks=True), ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError(_msg('text.0126'))
    return sha256(data).digest()


def _result_fields(record):
    # A result inventory needs measurements and real segmentation voxels.
    # Only omit the display layers of a retained 3D view. Never use this
    # projection for saving, reopening or validating an external document.
    if "bedEnabled" in record and "crop" in record and "bed" in record:
        for key in ("bedEnabled", "bedModel", "crop", "bed", "cropGrid"):
            record.pop(key, None)
    return record


def loads(data, *, retained_budget=None, results_only=False):
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError(_msg('text.0127'))
    try:
        record = json.loads(data, object_hook=_result_fields if results_only else None)
        return decode(record, retained_budget=retained_budget)
    except (TypeError, KeyError, OverflowError, RecursionError, zlib.error) as exc:
        raise ValueError(_msg('text.0128')) from exc


def retained_tabs(snapshots):
    """Decode already closed tabs on the save worker with one shared limit."""
    if sum(map(len, snapshots.values())) > MAX_DOCUMENT_BYTES:
        raise ValueError(_msg('text.0126'))
    budget = [MAX_MASK_VOXELS]
    for key, data in snapshots.items():
        yield dict(loads(data, retained_budget=budget), closedId=key)


def needs_background_decode(snapshot: bytes):
    """Only for compact snapshots produced by dumps, never external files."""
    return len(snapshot) >= 1024**2 or b'"$mask":' in snapshot or b'"$volumeMask":' in snapshot


