"""Local, explicit CT study manifest and native-grid mask inputs.

Only the fields returned by Region.public() can cross the research export boundary.
Paths, source series and mask versions stay in the local manifest / recovery store.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from hashlib import sha256
import io
from itertools import pairwise
import json
import math
from pathlib import Path
import re
from types import SimpleNamespace

import numpy as np
from isotome_ai import ct_radiomics
from isotome_ai.local_segmentation import same_grid
from isotome_core.mpr_voi import evaluate_voi
from isotome_core.nrrd_exchange import DEFAULT_EXCHANGE_LIMITS, read_nrrd, write_nrrd
from isotome_core.segmentation_masks import evaluate_mask
from isotome_core.utils import atomic_write

COLUMNS = ("study_id", "series_uid", "phase", "region_id", "mask_revision", "ct", "mask")
_STUDY = re.compile(r"S[0-9]{1,9}")
_REGION = re.compile(r"R[0-9]{1,9}")
_SERIES = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_INTEGER = re.compile(r"0|[1-9][0-9]{0,9}")


def digest(*fields):
    return sha256(json.dumps(fields, sort_keys=True, allow_nan=False).encode()).hexdigest()


def csv_bytes(columns, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def write_manifest(path, rows):
    atomic_write(Path(path), csv_bytes(COLUMNS, rows))


class InputError(ValueError):
    """Controlled reason codes only. Never forward exceptions or raw CSV fields."""


def _validate(study_id, series_uid, phase, region_id, revision):
    if not (_STUDY.fullmatch(study_id) and _REGION.fullmatch(region_id)
            and _SERIES.fullmatch(series_uid) and _INTEGER.fullmatch(phase)
            and int(phase) <= 2147483647
            and ((_INTEGER.fullmatch(revision) and 0 < int(revision) <= 2147483647)
                 or re.fullmatch("[0-9a-f]{8,64}", revision))):
        raise InputError("identity")


def _array_digest(array):
    return sha256(memoryview(np.ascontiguousarray(array)).cast("B")).hexdigest()


def write_region(folder, study_id, region_id, mask_revision, volume, record, phase=None,
                 *, cancelled=lambda: False):
    """Snapshot one frozen VOI or segmentation. Use a new private folder per selection.

    The caller resolves the original phase identifier to the current series index and
    updates the copy of record['phase'] accordingly. A non-phased CT uses None.
    """
    if cancelled():
        raise InterruptedError()
    folder = Path(folder)
    uid, index, revision = volume.series_uid, str(0 if phase is None else phase), str(mask_revision)
    _validate(study_id, uid, index, region_id, revision)
    if (record.get("phase") != phase or record["series"] != uid
            or record["kind"] not in ("voi", "segmentation")
            or volume.pixel_value_meta.unit.upper() != "HU" or record.get("pet")):
        raise InputError("source")
    if "mask" not in record:
        evaluation = evaluate_voi(volume, record["region"],
                                  threshold=record["threshold"] if record["kind"] == "segmentation" else None,
                                  percent=record["percent"], pet=False)
        record = dict(record, mask=evaluation.mask, mask_offset=evaluation.offset,
                      mask_affine=evaluation.geometry.voxel_to_patient)
    _, mask, offset, _ = ct_radiomics.mask_on_ct_grid(
        volume, dict(record, kind="segmentation"), modality="CT", phase=phase)
    pixels, affine = volume.modality_pixels, volume.geometry.voxel_to_patient
    meta = dict(study_id=study_id, series_uid=uid, phase=index)
    source = digest(meta, pixels.shape, pixels.dtype.str, affine.tolist(), _array_digest(pixels))
    ct_name = f"ct-{source}.nrrd"
    mask_name = f"mask-{source}-{region_id}.nrrd"
    if not (folder / ct_name).exists():
        write_nrrd(folder / ct_name, pixels, affine, metadata=dict(meta, modality="CT", unit="HU"),
                   compression_level=1, cancelled=cancelled)
    binary = np.zeros(pixels.shape, np.uint8)
    binary[tuple(slice(start, start + size) for start, size in zip(offset, mask.shape))] = mask
    mask_meta = dict(meta, region_id=region_id, mask_revision=revision)
    write_nrrd(folder / mask_name, binary, affine, metadata=mask_meta,
               compression_level=1, cancelled=cancelled)
    return dict(mask_meta, ct=ct_name, mask=mask_name)


@dataclass(frozen=True)
class Region:
    line: int
    study_id: str
    series_uid: str
    phase: int
    region_id: str
    mask_revision: str
    ct: Path
    mask: Path

    def public(self):
        key = digest(self.study_id, self.series_uid, self.phase, self.region_id)
        return dict(study_id=self.study_id, result_id=key, phase=self.phase, region_id=self.region_id)


@dataclass(frozen=True)
class Issue:
    line: int
    reason: str
    study_id: str = ""
    task: str = "preflight"


def _path(base, text):
    if not text:
        raise InputError("missing")
    if Path(text).is_absolute() or ":" in text or "\\" in text:
        raise InputError("path")
    path = (base / text).resolve()
    if not path.is_relative_to(base) or path.suffix.lower() != ".nrrd":
        raise InputError("path")
    return path


def read_manifest(path):
    path = Path(path).resolve()
    if path.stat().st_size > 8 * 1024**2:
        raise InputError("manifest")
    content = path.read_bytes()
    reader = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    if tuple(next(reader, ())) != COLUMNS:
        raise InputError("manifest")
    rows, issues, counts = [], [], Counter()
    for line, fields in enumerate(reader, 2):
        if len(fields) != len(COLUMNS):
            issues.append(Issue(line, "identity"))
            continue
        study, uid, phase, region, revision, ct, mask = fields
        if _INTEGER.fullmatch(phase):
            counts[study, int(phase), region] += 1
        try:
            _validate(study, uid, phase, region, revision)
            rows.append(Region(line, study, uid, int(phase), region, revision,
                               _path(path.parent, ct), _path(path.parent, mask)))
        except InputError as exc:
            issues.append(Issue(line, str(exc), study if _STUDY.fullmatch(study) else ""))
        except (ValueError, OSError, RuntimeError):
            issues.append(Issue(line, "path", study))
    if not rows and not issues:
        raise InputError("manifest")

    # Reject *all* sides of an ambiguous match. Never choose by file order.
    owners, sources = defaultdict(set), defaultdict(set)
    for row in rows:
        owners[row.series_uid].add(row.study_id)
        sources[row.series_uid, row.phase].add(row.ct)
    accepted = []
    for row in rows:
        if counts[row.study_id, row.phase, row.region_id] > 1:
            issues.append(Issue(row.line, "duplicate", row.study_id))
        elif len(owners[row.series_uid]) > 1 or len(sources[row.series_uid, row.phase]) > 1:
            issues.append(Issue(row.line, "source", row.study_id))
        else:
            accepted.append(row)
    return sha256(content).hexdigest(), accepted, issues


def _attached(path):
    if not path.is_file():
        raise InputError("missing")
    # A detached NRRD can name a second file which is absent from the manifest.
    with path.open("rb") as stream:
        for line in iter(lambda: stream.readline(1024**2 + 1), b""):
            # Match the decoder's Unicode whitespace handling.
            field = line.decode("utf-8").strip()
            if stream.tell() > 1024**2 or field.lower().startswith(("data file:", "datafile:")):
                raise InputError("format")
            if not field:
                break
    return read_nrrd(path)


class CtReader:
    """Keep at most one decoded CT, for adjacent masks in a single pass."""

    def __init__(self, regions):
        self._shared = {a.ct for a, b in pairwise(regions) if a.ct == b.ct}
        self._key = self._cached = None

    @staticmethod
    def _stamp(path):
        s = path.stat()
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns

    @staticmethod
    def _decode(path):
        image, affine, header = _attached(path)
        # The decoder returns a read-only view of an immutable pixel buffer.
        return image, affine, header, _array_digest(image)

    def read(self, path, cancelled):
        if self._key is not None and self._key[0] != path:
            self._key = self._cached = None
        if path not in self._shared:
            return self._decode(path)
        if not path.is_file():
            raise InputError("missing")
        # Do not trust a timestamp or a previous receipt. Hash the whole
        # attached file again, including its header, before reusing pixels.
        before = self._stamp(path)
        if before[2] > DEFAULT_EXCHANGE_LIMITS.max_uncompressed_bytes:
            self._key = self._cached = None
            return self._decode(path)
        checksum = sha256()
        with path.open("rb") as stream:
            remaining = before[2]
            while remaining:
                if cancelled():
                    raise InterruptedError()
                block = stream.read(min(remaining, 1024**2))
                if not block:
                    raise InputError("changed")
                checksum.update(block)
                remaining -= len(block)
        key = (path, checksum.digest())
        if key != self._key:
            self._key = self._cached = None
            decoded = self._decode(path)
        else:
            decoded = self._cached
        if self._stamp(path) != before:
            raise InputError("changed")
        self._key, self._cached = key, decoded
        return decoded


@dataclass
class Inputs:
    volume: SimpleNamespace
    record: dict
    fingerprint: str


def load_region(row: Region, cancelled=lambda: False, *, reader=None):
    image, affine, source, image_digest = (reader or CtReader(())).read(row.ct, cancelled)
    if cancelled():
        raise InterruptedError()
    labels, mask_affine, mask_info = _attached(row.mask)
    for header in (source, mask_info):
        if (header.get("series_uid") != row.series_uid or header.get("study_id") != row.study_id
                or header.get("phase") != str(row.phase)):
            raise InputError("source")
    if (mask_info.get("region_id") != row.region_id or mask_info.get("mask_revision") != row.mask_revision):
        raise InputError("source")
    if (source.get("modality") != "CT" or source.get("unit") != "HU"
            or source.get("sample units", "HU").strip('"') != "HU"):
        raise InputError("unit")
    if image.ndim != 3 or not same_grid(labels.shape, mask_affine, image.shape, affine):
        raise InputError("geometry")
    if not np.all((labels == 0) | (labels == 1)):
        raise InputError("binary")
    bounds = [np.flatnonzero(labels.any(axis=axes)) for axes in ((1, 2), (0, 2), (0, 1))]
    if not bounds[0].size:
        raise InputError("empty")
    selected = tuple(slice(axis[0], axis[-1] + 1) for axis in bounds)
    mask = labels[selected].astype(bool)
    if not np.isfinite(image[selected][mask]).all():
        raise InputError("samples")
    identity = digest(row.public(), row.mask_revision, image.dtype.str, image.shape, affine.tolist(),
                      mask_affine.tolist(), image_digest, _array_digest(labels))
    volume = SimpleNamespace(series_uid=row.series_uid, modality_pixels=image,
                             geometry=SimpleNamespace(voxel_to_patient=affine),
                             pixel_value_meta=SimpleNamespace(unit="HU"), fingerprint=identity)
    record = dict(kind="segmentation", series=row.series_uid, phase=row.phase, id=row.region_id,
                  mask=mask, mask_offset=tuple(axis[0] for axis in bounds), mask_affine=affine)
    try:
        ct_radiomics.mask_on_ct_grid(volume, record, modality="CT", phase=row.phase)
    except ValueError as exc:
        raise InputError("geometry") from exc
    return Inputs(volume, record, identity)


def statistics(inputs: Inputs):
    metrics = evaluate_mask(inputs.volume, inputs.record).metrics
    result = dict(voxel_count=metrics["count"], volume_cm3=metrics["volume"],
                  mean_hu=metrics["mean"], sd_hu=metrics["sd"])
    if not all(math.isfinite(value) for value in result.values()):
        raise InputError("samples")
    return result
