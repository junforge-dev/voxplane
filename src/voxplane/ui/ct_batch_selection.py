"""Prepare a private, resumable CT manifest from a frozen workspace selection."""
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtCore import QLockFile
from isotome_core.render_cancellation import check_render_cancelled, render_cancellation
from isotome_core.utils import atomic_write
from isotome_core.volume_manager import VolumeManager

from voxplane.application.ct_batch import InputError, digest, write_manifest, write_region


def _aliases(root, catalog, selected):
    """Codes are stable within the local profile, independent of selection order."""
    path = root / "aliases-v1.json"
    lock = QLockFile(str(path) + ".lock")
    if not lock.tryLock(2000):
        raise InputError("selection")
    try:
        index = json.loads(path.read_bytes()) if path.exists() else {"studies": {}, "regions": {}}
        studies, regions = index["studies"], index["regions"]
        for entries in (studies, regions):
            if set(entries.values()) != set(range(1, len(entries) + 1)):
                raise InputError("selection")
        result = {}
        for row in selected:
            series = catalog[row["_series_uid"]]
            # Only digests and ordinal numbers enter the private codebook.
            study = digest(series.study_instance_uid or series.series_instance_uid,
                           series.patient_id_issuer, series.patient_id)
            identity = row["result_id"]
            number = studies.setdefault(study, len(studies) + 1)
            region = regions.setdefault(identity, len(regions) + 1)
            result[identity] = (f"S{number:04d}", f"R{region:04d}")
        atomic_write(path, json.dumps(index).encode("utf-8"))
        return result
    finally:
        lock.unlock()


def write_selection(root, catalog, selected, cancel):
    """Worker thread only. No live controllers, shared volume cache or UI paths."""
    from voxplane.ui.workspace_results import evaluate_region, mask_source, region_metrics, region_revision

    groups = defaultdict(list)
    identities = set()
    for row in selected:
        key, uid = row["result_id"], row["_series_uid"]
        series = catalog.get(uid)
        if (key in identities or row["status"] != "ready" or row["type"] not in ("voi", "segmentation")
                or series is None or series.modality.upper() != "CT"
                or series.study_instance_uid != row["_study_uid"] or not row["_volume_fingerprint"]):
            raise InputError("changed")
        identities.add(key)
        groups[uid, row["_phase_identifier"]].append(row)
    if not groups:
        raise InputError("changed")

    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if cancel.is_set():
        raise InterruptedError()
    aliases = _aliases(root, catalog, selected)
    root = root / "selections"
    root.mkdir(mode=0o700, exist_ok=True)
    destination = root / uuid4().hex
    with TemporaryDirectory(dir=root, prefix=".prepare-") as temporary, render_cancellation(cancel):
        folder = Path(temporary) / "snapshot"
        folder.mkdir(mode=0o700)
        manifest, origins = [], []
        for (uid, identifier), group in groups.items():
            check_render_cancelled()
            series = catalog[uid]
            phase = None
            if identifier is not None:
                if identifier not in series.phase_identifiers:
                    raise InputError("changed")
                phase = series.phase_identifiers.index(identifier)
            # Keep only one native CT volume, including for multiple masks on it.
            volume = VolumeManager().get_or_build(series, identifier)
            for row in group:
                check_render_cancelled()
                record = deepcopy(row["_record"])
                if (volume.fingerprint != row["_volume_fingerprint"]
                        or record["id"] != row["_mask_id"] or record["kind"] != row["type"]):
                    raise InputError("changed")
                native = volume.in_unit(record["unit"])
                evaluated = evaluate_region(native, record)
                source = mask_source(evaluated.mask, evaluated.offset)
                if (source != row["_mask_source"] or region_revision(record, source) != row["mask_revision"]
                        or any(row.get(k) != v for k, v in region_metrics(evaluated).items())):
                    raise InputError("changed")
                alias, region = aliases[row["result_id"]]
                manifest.append(write_region(
                    folder, alias, region, row["mask_revision"], native,
                    dict(record, phase=phase, mask=evaluated.mask, mask_offset=evaluated.offset,
                         mask_affine=evaluated.geometry.voxel_to_patient),
                    phase, cancelled=cancel.is_set))
                origins.append(dict(study_id=alias, region_id=region, result_id=row["result_id"],
                                    revision=row["revision"], mask_revision=row["mask_revision"]))
                del record, native, evaluated
            del volume
        check_render_cancelled()
        write_manifest(folder / "manifest.csv", manifest)
        (folder / "source-results.json").write_text(json.dumps(dict(
            schema="voxplane.ct-selection.v1", regions=origins), indent=2) + "\n", encoding="utf-8")
        check_render_cancelled()
        # Only complete snapshots can appear in the recovery directory.
        folder.rename(destination)
    return destination / "manifest.csv"
