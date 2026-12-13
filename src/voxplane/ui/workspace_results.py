"""Result inventory assembled from the same value objects for live and retained views.

Keys starting with "_" never cross the research export boundary. In particular, a
report number, live tab ID or the order of iteration is not an object identity.
"""
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import math

import numpy as np

from voxplane import __version__
from voxplane.core.workspace_state import fingerprint, loads
from voxplane.model.measure import AngleMeasurement, RoiMeasurement
from voxplane.ui.workspace_snapshot import view_key


def result_id(kind, *ids):
    # Existing measurements and masks already carry UUIDs. Hash legacy identifiers
    # too so that a free-form identifier can never leak into a research table.
    return fingerprint((kind, *ids)).hex()[:32]


def evaluate_region(volume, record):
    """Evaluate a frozen VOI on its native source in the record's unit."""
    if "mask" in record:
        from voxplane.core.segmentation_masks import evaluate_mask
        return evaluate_mask(volume, record)
    from voxplane.core.mpr_voi import evaluate_voi
    return evaluate_voi(volume, record["region"],
                        threshold=record["threshold"] if record["kind"] == "segmentation" else None,
                        percent=record["percent"], pet=record["pet"])


def region_metrics(result):
    metrics = result.metrics
    return dict(threshold=result.threshold, volume_cm3=metrics["volume"], pixel_count=metrics["count"],
                mean=metrics["mean"], std=metrics["sd"], minimum=metrics["minimum"], maximum=metrics["maximum"])


def mask_source(mask, offset):
    return dict(mask_offset_kji=list(map(int, offset)), mask_shape_kji=list(mask.shape),
                mask_sha256=sha256(np.packbits(mask)).hexdigest())


def region_revision(record):
    return fingerprint({k: record.get(k) for k in (
        "id", "series", "phase", "kind", "region", "threshold", "percent", "pet",
        "unit", "unitLabel", "mask", "mask_offset", "mask_affine")}).hex()


def region_summaries(voi):
    """Keep scalar values for inactive phases, never a second copy of a mask."""
    saved = {}
    for record in voi.records:
        key = record["id"]
        evaluation = voi.evaluations.get(key)
        if evaluation is not None:
            volume = voi.sources.get(record["series"])
            saved[key] = dict(revision=region_revision(record), metrics=region_metrics(evaluation),
                              version=__version__, fingerprint=getattr(volume, "fingerprint", ""),
                              source=mask_source(evaluation.mask, evaluation.offset))
        elif key in voi._region_summaries:
            saved[key] = voi._region_summaries[key]
    return saved


def _live(tab):
    views = {}
    for view in tab.viewports_by_id.values():
        measure = getattr(view, "_measure_controller", None)
        if measure is not None:
            views[view_key(view)] = dict(measure.persistent_state(), editing=measure.has_active_transaction)
    voi = getattr(tab, "_voi_controller", None)
    return dict(type=tab.tab_config.tab_type.value, series=[s.series_uid for s in tab.tab_config.series_metas],
                edits=dict(views=views, voi=voi.records if voi else []),
                regionResults=region_summaries(voi) if voi else {},
                editing=bool(voi and voi._draft),
                phaseIdentifiers=getattr(tab, "_phase_identifiers", ()),
                ctAnalysis=getattr(tab, "_ct_analysis", {}))


def _ai_reviews(groups, records):
    """Associate masks with the exact reviewing run, including a manually outlined nodule."""
    from voxplane.core.ct_analysis_state import review_rows, task_runs
    for group in groups.values():
        for task in ("nodules", "renalCysts"):
            for run in task_runs(group, task):
                for index, lesion in enumerate(review_rows(run, task)):
                    mask_id = lesion.get("id", "")
                    if task == "nodules":
                        source = dict(fingerprint=run["fingerprint"], checkpoint=run.get("checkpoint_sha256", ""),
                                      box=lesion["box_lps_mm"])
                        mask_id = next((r["id"] for r in records if r.get("nodule_candidate") == source
                                        and r["series"] == run["series"] and r.get("phase") == run.get("phase")), "")
                    yield task, run, index, lesion, mask_id


class _Inventory:
    def __init__(self, catalog):
        self.catalog = catalog
        self.rows = []
        self.sources = {}
        self.patients = {}
        self.studies = {}
        self.series = {}
        self.fingerprints = {}

    def _source(self, uid):
        if uid not in self.sources:
            series = self.catalog.get_series(uid)
            files = {i.path for group in (series, *series.phases) for i in group.instances} if series else set()
            self.sources[uid] = series, bool(files) and all(p.is_file() for p in files)
        return self.sources[uid]

    def add(self, uid, kind, ids, content, *, status="ready", phase=None, identifier=None, **data):
        series, available = self._source(uid)
        study = getattr(series, "study_instance_uid", "")
        patient = (series.patient_id_issuer, series.patient_id, series.patient_name) if series else ()
        if not any(patient):
            patient = (study or uid,)
        if phase is not None:
            if not 0 <= phase < len(self.identifiers):
                status = "stale"
            else:
                identifier = self.identifiers[phase]
        phase_number = None
        if identifier is not None and series:
            if identifier not in series.phase_identifiers:
                status = "stale"
            else:
                phase_number = series.phase_identifiers.index(identifier) + 1
        if not available or self.unavailable:
            status = "missing"
        row = dict(result_id=result_id(kind, *ids), type=kind, status=status,
                   revision=fingerprint((uid, study, patient, identifier, content)).hex(),
                   patient=self.patients.setdefault(patient, f"P{len(self.patients) + 1:03d}"),
                   study=self.studies.setdefault(study, f"E{len(self.studies) + 1:03d}"),
                   series=self.series.setdefault(uid, f"S{len(self.series) + 1:03d}"),
                   modality=getattr(series, "modality", ""), phase=phase_number, slice=None, unit="",
                   _series_uid=uid, _study_uid=study, _patient_key=patient, _phase_identifier=identifier,
                   _phase_index=phase, _tab_id=self.tab_id, _closed_key=self.closed_key, _mask_id="",
                   _sop_uid="", _volume_fingerprint="", features={}, feature_units={})
        row.update(data)
        if available and row["_volume_fingerprint"] and row["status"] != "missing":
            from voxplane.core.volume_manager import series_fingerprint
            key = (uid, identifier)
            if key not in self.fingerprints:
                phase_record = series.phase_by_identifier(identifier) if identifier is not None else None
                try:
                    self.fingerprints[key] = series_fingerprint(
                        replace(series, instances=phase_record.instances) if phase_record else series)
                except OSError:
                    self.fingerprints[key] = None
            if self.fingerprints[key] != row["_volume_fingerprint"]:
                row["status"] = "stale"
        self.rows.append(row)
        return row

    def collect(self, snapshot, *, tab_id="", closed_key=""):
        if snapshot["type"] == "cpr":
            return  # Path measurements retain their dedicated workflow.
        self.tab_id, self.closed_key = tab_id, closed_key
        self.identifiers = snapshot.get("phaseIdentifiers", ())
        self.unavailable = any(self.catalog.get_series(uid) is None for uid in snapshot["series"])
        edits = snapshot.get("edits", {})
        for key, state in edits.get("views", {}).items():
            for mid, item in state.get("measurements", {}).items():
                self.measurement(key, state, mid, item)
        records = edits.get("voi", [])
        groups = snapshot.get("ctAnalysis", {})
        reviews = list(_ai_reviews(groups, records)) if groups else []
        decisions = {}
        for task, run, index, lesion, mask_id in reviews:
            if mask_id:
                decisions[mask_id] = lesion.get("review", "pending")
        masks = {}
        for record in records:
            key = record["id"]
            summary = snapshot.get("regionResults", {}).get(key, {})
            source = summary.get("source", {})
            version = summary.get("version", "")
            status = "ready"
            metrics = summary.get("metrics", {})
            digest = region_revision(record)
            if snapshot.get("editing"):
                status = "draft"
            elif not metrics or summary.get("revision") != digest:
                status = "stale"
            elif not metrics["pixel_count"]:
                status = "empty"
            elif key in decisions and decisions[key] != "accepted":
                status = decisions[key]
            elif "mask" in record and source != mask_source(record["mask"], record["mask_offset"]):
                status = "stale"
            row = self.add(record["series"], record["kind"], (key,),
                           (digest, summary, record.get("name"), decisions.get(key)),
                           status=status, phase=record.get("phase"), unit=record["unitLabel"],
                           name=record.get("name", ""), _mask_id=key, _record=record,
                           _volume_fingerprint=summary.get("fingerprint", ""), _mask_source=source,
                           view="3D", algorithm="VoxPlane", version=version, mask_revision=digest, **metrics)
            masks[key] = row
        for group in groups.values():
            for mask_id, report in group.get("radiomics", {}).items():
                mask = masks.get(mask_id)
                if (not mask or mask["_series_uid"] != report["series"]
                        or mask["_phase_index"] != report.get("phase")
                        or mask["_volume_fingerprint"] != report["fingerprint"]
                        or not mask["_mask_source"]
                        or any(report["source"].get(k) != v for k, v in mask["_mask_source"].items())):
                    status = "stale"
                else:
                    status = mask["status"]
                self.add(report["series"], "radiomics", (mask_id, report["source"].get("run_id", report["completed"])),
                         (report, mask and mask["revision"]), phase=report.get("phase"), status=status,
                         view="3D", name=report["maskName"], _mask_id=mask_id,
                         _volume_fingerprint=report["fingerprint"], _report=report,
                         _record=mask and mask["_record"], _mask_source=report["source"],
                         mask_revision=mask["mask_revision"] if status == "ready" else "",
                         algorithm=report["engine"], version=report["version"],
                         features={f["name"]: f["value"] for f in report["features"]},
                         feature_units={f["name"]: f["unit"] for f in report["features"]})
        for task, run, index, lesion, mask_id in reviews:
            review = lesion.get("review", "pending")
            status = "ready" if review == "accepted" else review
            run_id = run.get("runId", "legacy")
            subject = lesion.get("id") or lesion["box_lps_mm"]
            row = self.add(run["series"], task, (run_id, run["fingerprint"], subject),
                           (run["fingerprint"], run.get("version"), lesion), phase=run.get("phase"),
                           status=status, _mask_id=mask_id, _volume_fingerprint=run["fingerprint"],
                           _run_id=run_id, _lesion_index=index, view="3D", review=review,
                           algorithm=run.get("model", task), version=run.get("version", ""))
            if task == "nodules":
                row["score"] = lesion.get("score")
            else:
                row["estimate_ml"] = lesion.get("volume_ml")

    def measurement(self, key, state, mid, item):
        kind = "angle" if isinstance(item, AngleMeasurement) else str(item.kind)
        if kind not in ("curve", "angle", "length", "rect", "ellipse", "freehand"):
            return
        frame = state.get("frames", {}).get(mid)
        source = state.get("sources", {}).get(mid, {})
        params = source.get("parameters", {})
        info = state.get("presentation", {}).get(mid, {})
        name = info.get("name", "")
        version = info.get("version", "")
        plane = key.split("|")[1]
        row = self.add(item.series_uid, kind, (mid,), (key, item, frame, source, name, version),
                       identifier=params.get("phase_identifier"), slice=item.slice_index + 1,
                       _sop_uid=item.sop_instance_uid, _view_key=key, _measurement_id=mid,
                       _frame=frame, _source=source, _item=item, view=plane,
                       status="draft" if state.get("editing") else "ready",
                       name=name, algorithm="VoxPlane", version=version)
        if frame and len(frame) > 5 and len(frame[5]) >= 11:
            row["origin"] = " / ".join(f"{v:.7g}" for v in frame[5][2:5])
            row["orientation"] = " / ".join(f"{v:.7g}" for v in frame[5][5:11])
        series = self.catalog.get_series(item.series_uid)
        if plane == "stack" and series and row["status"] == "ready":
            if not 0 <= item.slice_index < len(series.instances):
                row["status"] = "stale"
            else:
                instance = series.instances[item.slice_index]
                row["_frame_index"] = instance.frame_index
                if instance.sop_instance_uid != item.sop_instance_uid or (
                        "frameIndex" in source and source["frameIndex"] != instance.frame_index):
                    row["status"] = "stale"
        if isinstance(item, RoiMeasurement):
            for field in ("width_mm", "height_mm", "area_mm2", "perimeter_mm", "pixel_count", "mean",
                          "std", "minimum", "maximum", "unit"):
                row[field] = getattr(item.metrics, field)
            value = row["area_mm2"]
        elif kind == "angle":
            row["angle_deg"] = value = item.angle
        else:
            row["length_mm"] = value = item.length_mm
        if row["status"] == "ready" and (value is None or not math.isfinite(value)):
            row["status"] = "stale"


def collect_results(workspace, catalog, scope="workspace"):
    """Return local values, including provenance. Do not serialize rows wholesale."""
    if scope not in ("study", "tab", "open", "workspace"):
        raise ValueError("Unknown result scope")
    inventory = _Inventory(catalog)
    if scope == "tab":
        tabs = [workspace.activeTab] if workspace.activeTab else []
    else:
        tabs = workspace.all_tabs() if hasattr(workspace, "all_tabs") else workspace._tab_dict.values()
    for tab in tabs:
        inventory.collect(_live(tab), tab_id=tab.tab_config.tab_id)
    if scope in ("study", "workspace"):
        registry = getattr(workspace, "registry", workspace)
        for key, data in registry._closed_tab_snapshots.items():
            if key not in registry._session_only_closed:
                inventory.collect(loads(data), closed_key=key)
    counts = Counter(r["result_id"] for r in inventory.rows)
    for row in inventory.rows:
        if counts[row["result_id"]] > 1:
            row["status"] = "ambiguous"
    if scope == "study":
        uid = getattr(getattr(workspace.activeViewport, "viewport_config", None), "series_uid", None)
        series = catalog.get_series(uid) if uid else None
        return [row for row in inventory.rows if series and row["_study_uid"] == series.study_instance_uid]
    return inventory.rows
