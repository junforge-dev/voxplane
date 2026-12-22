"""Result inventory assembled from the same value objects for live and retained views.

Keys starting with "_" never cross the research export boundary. In particular, a
report number, live tab ID or the order of iteration is not an object identity.
"""
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from sys import float_info
import math

import numpy as np

from voxplane import __version__
from voxplane.application.measurement_values import report_slice_number
from voxplane.core.workspace_state import fingerprint, loads
from voxplane.i18n import message
from voxplane.model import MprPlane
from voxplane.model.measure import AngleMeasurement, RoiMeasurement
from voxplane.ui.workspace_snapshot import view_key


def result_id(kind, *ids):
    # Existing measurements and masks already carry UUIDs. Hash legacy identifiers
    # too so that a free-form identifier can never leak into a research table.
    return fingerprint((kind, *ids)).hex()[:32]


def study_owner(series):
    """Local grouping only. A name cannot establish identity across studies."""
    study = (("study", series.study_instance_uid) if series.study_instance_uid
             else ("series", series.series_instance_uid))
    # Preserve the additional name consistency check when IDs collide.
    patient = (series.patient_id_issuer, series.patient_id, series.patient_name)
    if series.patient_id_scope is None:
        patient += (("incomplete", series.series_instance_uid),)
    elif series.patient_id_scope:
        patient += (series.patient_id_scope,)
    if not series.patient_id:
        patient += (study,)
    return patient, study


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


def region_revision(record, source):
    # Incorporate the already computed digest. Never trust an array identity
    # between calls, including across undo or an in-place pixel change.
    return fingerprint(({k: record.get(k) for k in (
        "id", "series", "phase", "kind", "region", "threshold", "percent", "pet",
        "unit", "unitLabel", "mask_offset", "mask_affine")}, source)).hex()


def region_summaries(voi, *, mask_ids=None):
    """Keep scalar values for inactive phases, never a second copy of a mask."""
    saved = {}
    for record in voi.records:
        key = record["id"]
        if mask_ids is not None and key not in mask_ids:
            continue
        evaluation = voi.evaluations.get(key)
        if evaluation is not None:
            volume = voi.sources.get(record["series"])
            source = mask_source(evaluation.mask, evaluation.offset)
            saved[key] = dict(revision=region_revision(record, source), metrics=region_metrics(evaluation),
                              version=__version__, fingerprint=getattr(volume, "fingerprint", ""), source=source)
        elif key in voi._region_summaries:
            saved[key] = voi._region_summaries[key]
    return saved


def _live(tab, mask_ids):
    views, drafts = {}, []
    for view in tab.viewports_by_id.values():
        measure = getattr(view, "_measure_controller", None)
        if measure is not None:
            current = measure._active_transaction
            draft = current.draft if current else None
            key = draft.measurement_id if draft else ""
            state = measure.persistent_state()
            stale = {mid for mid, frame in state.get("frames", {}).items()
                     if frame == measure.frame_key and not measure.matches_frame_pixels(mid)}
            views[view_key(view)] = dict(state, editing=key, stale=stale)
            if draft and key not in measure._measurements:
                kind = str(getattr(draft, "kind", "angle"))
                if kind != "arrow":
                    drafts.append((draft.series_uid, kind, key, view.viewport_config.viewport_type.value))
    voi = getattr(tab, "_voi_controller", None)
    editing = ""
    if voi and voi._draft:
        draft = voi._draft
        if draft.get("record"):
            editing = draft["record"]["id"]
        else:
            drafts.append((draft["viewport"]._voi_volume.series_uid, draft["kind"],
                           draft.get("id", tab.tab_config.tab_id), "3D"))
    return dict(type=tab.tab_config.tab_type.value, series=[s.series_uid for s in tab.tab_config.series_metas],
                edits=dict(views=views, voi=voi.records if voi else []),
                regionResults=region_summaries(voi, mask_ids=mask_ids) if voi else {},
                drafts=drafts, editing=editing, phaseIdentifiers=getattr(tab, "_phase_identifiers", ()),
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


def reference_slice_label(row):
    """Localize the phase when the frozen report is rendered, like the table."""
    value = report_slice_number(row)
    phase = row.get("phase")
    if type(phase) is int and phase > 0:
        return str(value) + message("text.0189", value1=phase)
    return value


def report_frame_details(frame, source=None):
    """Read a saved pose and resolve the phase without trusting either record."""
    if not isinstance(frame, tuple) or len(frame) not in (6, 7):
        return None
    uid, sop, index, rows, columns, pose = frame[:6]
    context = frame[6] if len(frame) == 7 else ()
    if (not isinstance(uid, str) or (sop is not None and not isinstance(sop, str))
            or type(index) is not int or index < 0
            or any(type(n) is not int or n < 1 for n in (rows, columns))
            or not isinstance(pose, tuple) or len(pose) < 2 or not isinstance(context, tuple)):
        return None
    if len(pose) >= 11 and not all(type(v) in (int, float) and abs(v) <= float_info.max for v in pose[2:11]):
        return None
    phase = context[-1] if len(context) >= 2 and context[-2] == "phase" else None
    if phase is not None and type(phase) is not int:
        return None
    if source:
        params = source.get("parameters", {})
        if not isinstance(params, dict):
            return None
        requested = params.get("phase_identifier")
        if requested is not None:
            if type(requested) is not int or (phase is not None and phase != requested):
                return None
            phase = requested
    return phase, pose


def matches_report_sampling(row, frame, source):
    """Bind the saved frame and rendering request to the result's own source.

    A different, internally consistent frame/request pair can still pass pixel
    verification. Older table-only results may have no saved request.
    """
    uid, phase = row["_series_uid"], row["_phase_identifier"]
    kind = source.get("kind")
    if phase is not None and row["phase"] is None:
        return False  # This saved phase is absent from the current catalog.
    if frame is None:
        return not kind
    details = report_frame_details(frame, source)
    if (details is None or frame[0] != uid or (row["_sop_uid"] and frame[1] != row["_sop_uid"])
            or frame[2] != row["slice"] - 1 or (details[0] is not None and details[0] != phase)):
        return False
    if not kind:
        return True
    params = source.get("parameters", {})
    if params.get("series_uid") != uid:
        return False
    index = row["_stack_index"]
    if index is not None:
        return kind == "stack" and params.get("slice_index") == index
    if kind != "mpr" or params.get("phase_identifier") != phase:
        return False
    # Two orthogonal planes can have the same slice ordinal and no SOP UID.
    # Compare the owning viewport, independent of display roll or obliquity.
    plane = row["_view_type"]
    return plane not in tuple(MprPlane) or (params.get("plane") == plane and source.get("cpr") is None)


def _historical_hu_is_stale(row, series):
    """Keep legacy values inspectable without exporting them as current HU."""
    if (row["status"] != "ready" or row["unit"] != "HU" or not series
            or series.modality.upper() != "CT"):
        return False
    if row["view"] == "stack":
        index = row["slice"] - 1
        return not (0 <= index < len(series.instances) and series.instances[index].ct_hu_pixels)
    phase = row["_phase_identifier"]
    group = series.phase_by_identifier(phase) if phase is not None else series
    return not group or not group.instances or not all(i.ct_hu_supported for i in group.instances)


class _Inventory:
    def __init__(self, catalog):
        self.catalog = catalog
        self.rows = []
        self.sources = {}
        self.patients = {}
        self.studies = {}
        self.series = {}
        self.fingerprints = {}

    def add(self, uid, kind, ids, content, *, status="ready", phase=None, identifier=None, **data):
        series = self.catalog.get_series(uid)
        study = getattr(series, "study_instance_uid", "")
        owner = study_owner(series) if series else (("unresolved", uid), ("series", uid))
        patient = owner[0]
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
        key = (uid, identifier)
        if series and key not in self.sources:
            phase_record = series.phase_by_identifier(identifier) if identifier is not None else None
            instances = phase_record.instances if phase_record else series.instances
            self.sources[key] = bool(instances) and all(p.is_file() for p in {i.path for i in instances})
        if not self.sources.get(key) or self.unavailable:
            status = "missing"
        row = dict(result_id=result_id(kind, *ids), type=kind, status=status,
                   revision=fingerprint((uid, study, patient, identifier, content)).hex(),
                   patient=self.patients.setdefault(patient, f"P{len(self.patients) + 1:03d}"),
                   study=self.studies.setdefault(owner, f"E{len(self.studies) + 1:03d}"),
                   series=self.series.setdefault(uid, f"S{len(self.series) + 1:03d}"),
                   modality=getattr(series, "modality", ""), phase=phase_number, slice=None, unit="",
                   _series_uid=uid, _study_uid=study, _study_owner=owner, _patient_key=patient, _phase_identifier=identifier,
                   _phase_index=phase, _tab_id=self.tab_id, _closed_key=self.closed_key, _mask_id="",
                   _sop_uid="", _volume_fingerprint="", features={}, feature_units={}, _group_index=self.group)
        row.update(data)
        if row["_volume_fingerprint"] and row["status"] != "missing":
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

    def collect(self, snapshot, *, tab_id="", closed_key="", mask_ids=None, group=None,
                missing=False, live_voi=None):
        if snapshot["type"] == "cpr":
            return  # Path measurements retain their dedicated workflow.
        self.tab_id, self.closed_key = tab_id, closed_key
        self.identifiers = snapshot.get("phaseIdentifiers", ())
        self.unavailable = missing or any(self.catalog.get_series(uid) is None for uid in snapshot["series"])
        if snapshot["type"] == "comparempr":
            # The outer tab repeats planar edits. Each child owns a distinct VOI collection.
            for i, child in enumerate(snapshot["mprCompare"]["groups"]):
                self.collect(child, closed_key=closed_key, group=i, mask_ids=mask_ids, missing=self.unavailable)
            return
        self.group = group
        for uid, kind, key, view in snapshot.get("drafts", ()):
            self.add(uid, kind, (key,), (), status="draft", view=view, algorithm="VoxPlane", version=__version__)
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
            if mask_ids is not None and key not in mask_ids:
                continue
            summary = snapshot.get("regionResults", {}).get(key, {})
            source = summary.get("source", {})
            version = summary.get("version", "")
            status = "ready"
            metrics = summary.get("metrics", {})
            evaluation = live_voi.evaluations.get(key) if live_voi else None
            # A fixed-mask evaluation normally owns the exact same array. Hash it
            # only once per capture, but recheck a replaced or restored array.
            actual = source
            if "mask" in record and (evaluation is None or evaluation.mask is not record["mask"]):
                actual = mask_source(record["mask"], record["mask_offset"])
            digest = region_revision(record, actual)
            if snapshot.get("editing") == key:
                status = "draft"
            elif (not metrics or summary.get("revision") != digest or source != actual
                  or live_voi and live_voi._phase == record.get("phase") and evaluation is None):
                status = "stale"
            elif not metrics["pixel_count"]:
                status = "empty"
            elif key in decisions and decisions[key] != "accepted":
                status = decisions[key]
            row = self.add(record["series"], record["kind"], (key,),
                           (digest, summary, record.get("name"), decisions.get(key)),
                           status=status, phase=record.get("phase"), unit=record["unitLabel"],
                           name=record.get("name", ""), _mask_id=key, _record=record,
                           _volume_fingerprint=summary.get("fingerprint", ""), _mask_source=source,
                           view="3D", algorithm="VoxPlane", version=version, mask_revision=digest, **metrics)
            if _historical_hu_is_stale(row, self.catalog.get_series(record["series"])):
                row["status"] = "stale"
            masks[key] = row
        for group in groups.values():
            for mask_id, report in group.get("radiomics", {}).items():
                if mask_ids is not None and mask_id not in mask_ids:
                    continue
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
        identifier, pose = report_frame_details(frame, source) or (None, ())
        info = state.get("presentation", {}).get(mid, {})
        name = info.get("name", "")
        version = info.get("version", "")
        plane = key.split("|")[1]
        row = self.add(item.series_uid, kind, (mid,), (key, item, frame, source, name, version),
                       identifier=identifier, slice=item.slice_index + 1,
                       _view_type=plane, _stack_index=item.slice_index if plane == "stack" else None,
                       _sop_uid=item.sop_instance_uid, _view_key=key, _measurement_id=mid,
                       _frame=frame, _source=source, _item=item, view=plane,
                       status="draft" if state.get("editing") == mid else "ready",
                       name=name, algorithm="VoxPlane", version=version)
        if len(pose) >= 11:
            row["_plane_pose"] = pose[:11]
            row["origin"] = " / ".join(f"{v:.7g}" for v in pose[2:5])
            row["orientation"] = " / ".join(f"{v:.7g}" for v in pose[5:11])
        series = self.catalog.get_series(item.series_uid)
        if row["status"] == "ready" and (mid in state.get("stale", ())
                                         or not matches_report_sampling(row, frame, source)):
            row["status"] = "stale"
        if plane == "stack" and series and row["status"] == "ready":
            if not 0 <= item.slice_index < len(series.instances):
                row["status"] = "stale"
            else:
                instance = series.instances[item.slice_index]
                row["_frame_index"] = instance.frame_index
                from voxplane.application.view_capabilities import permits_measurement_result
                if (not permits_measurement_result(instance)
                        or instance.sop_instance_uid != item.sop_instance_uid
                        or ("frameIndex" in source and source["frameIndex"] != instance.frame_index)):
                    row["status"] = "stale"
        if isinstance(item, RoiMeasurement):
            for field in ("width_mm", "height_mm", "area_mm2", "perimeter_mm", "pixel_count", "mean",
                          "std", "minimum", "maximum", "unit"):
                row[field] = getattr(item.metrics, field)
            if _historical_hu_is_stale(row, series):
                row["status"] = "stale"
            value = row["area_mm2"]
        elif kind == "angle":
            row["angle_deg"] = value = item.angle
        else:
            row["length_mm"] = value = item.length_mm
        if row["status"] == "ready" and (value is None or not math.isfinite(value)):
            row["status"] = "stale"


def collect_results(workspace, catalog, scope="workspace", *, selection=None):
    """Return local values, including provenance. Do not serialize rows wholesale."""
    if scope not in ("study", "tab", "open", "workspace"):
        raise ValueError("Unknown result scope")
    inventory = _Inventory(catalog)
    if scope == "tab":
        tabs = [workspace.activeTab] if workspace.activeTab else []
    else:
        tabs = workspace.all_tabs() if hasattr(workspace, "all_tabs") else workspace._tab_dict.values()
    # Recheck every selected object against its original owner. Never trust a
    # cached mask digest and never decompress an unrelated retained tab on save.
    owners = {(r["_tab_id"], r["_closed_key"]) for r in selection} if selection else None
    mask_ids = {r["_mask_id"] for r in selection} if selection else None
    for tab in tabs:
        tab_id = tab.tab_config.tab_id
        if owners is not None and (tab_id, "") not in owners:
            continue
        groups = getattr(tab, "groups", ())
        for index, group in enumerate(groups or (tab,)):
            inventory.collect(_live(group, mask_ids), tab_id=tab_id, group=index if groups else None,
                              mask_ids=mask_ids, live_voi=getattr(group, "_voi_controller", None))
    if scope in ("study", "workspace"):
        registry = getattr(workspace, "registry", workspace)
        for key, data in registry._closed_tab_snapshots.items():
            if key not in registry._session_only_closed and (owners is None or ("", key) in owners):
                inventory.collect(loads(data, results_only=True), closed_key=key, mask_ids=mask_ids,
                                  missing=key in registry._unresolved_tabs)
    counts = Counter(r["result_id"] for r in inventory.rows)
    for row in inventory.rows:
        if counts[row["result_id"]] > 1:
            row["status"] = "ambiguous"
    if scope == "study":
        uid = getattr(getattr(workspace.activeViewport, "viewport_config", None), "series_uid", None)
        series = catalog.get_series(uid) if uid else None
        owner = study_owner(series) if series else None
        return [row for row in inventory.rows if row["_study_owner"] == owner]
    return inventory.rows
