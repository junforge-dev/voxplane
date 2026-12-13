"""Prepare a private, resumable CT manifest from a frozen workspace selection."""
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from isotome_core.render_cancellation import check_render_cancelled, render_cancellation
from isotome_core.volume_manager import VolumeManager

from voxplane.application.ct_batch import InputError, write_manifest, write_region


def write_selection(root, catalog, selected, cancel):
    """Worker thread only. No live controllers, shared volume cache or UI paths."""
    from voxplane.ui.workspace_results import region_revision

    groups = defaultdict(list)
    identities = set()
    studies = {}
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

    root = Path(root) / "selections"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = root / uuid4().hex
    with TemporaryDirectory(dir=root, prefix=".prepare-") as temporary, render_cancellation(cancel):
        folder = Path(temporary) / "snapshot"
        folder.mkdir(mode=0o700)
        manifest, origins = [], []
        for (uid, identifier), group in groups.items():
            check_render_cancelled()
            series = catalog[uid]
            study = (series.study_instance_uid or uid, series.patient_id_issuer, series.patient_id)
            alias = studies.setdefault(study, f"S{len(studies) + 1:04d}")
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
                        or record["id"] != row["_mask_id"] or record["kind"] != row["type"]
                        or region_revision(record) != row["mask_revision"]):
                    raise InputError("changed")
                region = f"R{len(manifest) + 1:04d}"
                manifest.append(write_region(
                    folder, alias, region, row["mask_revision"], volume.in_unit(record["unit"]),
                    dict(record, phase=phase), phase, cancelled=cancel.is_set))
                origins.append(dict(study_id=alias, region_id=region, result_id=row["result_id"],
                                    revision=row["revision"], mask_revision=row["mask_revision"]))
                del record
            del volume
        check_render_cancelled()
        write_manifest(folder / "manifest.csv", manifest)
        (folder / "source-results.json").write_text(json.dumps(dict(
            schema="voxplane.ct-selection.v1", regions=origins), indent=2) + "\n", encoding="utf-8")
        check_render_cancelled()
        # Only complete snapshots can appear in the recovery directory.
        folder.rename(destination)
    return destination / "manifest.csv"
