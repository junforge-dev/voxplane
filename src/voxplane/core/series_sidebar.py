"""Patient / study / series rows for the virtualized sidebar."""
from voxplane.i18n import message as _msg

from hashlib import sha1

from voxplane.model import DicomSeriesRecord
from voxplane.core.clip_index import clip_index
from voxplane.core.study_datetime import format_study_date, format_study_time
from voxplane.application.view_capabilities import original_only_reason, presentation_label


def patient_key(series: DicomSeriesRecord) -> str:
    # Names are not unique identifiers. With no patient ID, keep studies separate.
    if series.patient_id_scope is None:
        identity = ("incomplete", series.study_instance_uid, series.series_instance_uid)
    elif series.patient_id:
        identity = (series.patient_id, series.patient_id_issuer)
        if series.patient_id_scope:
            identity += (series.patient_id_scope,)
    else:
        identity = ("study", series.study_instance_uid or series.series_instance_uid,
                    series.patient_id_issuer, series.patient_id_scope)
    # A name cannot establish a match. It can contradict a reused local ID.
    if series.patient_name:
        identity += (("name", series.patient_name),)
    return "patient-" + sha1(repr(identity).encode()).hexdigest()


def study_label(series: DicomSeriesRecord) -> str:
    date = format_study_date(series.study_date)
    label = date or _msg("reading.invalidDate" if series.study_date.strip() else "text.0257")
    time = format_study_time(series.study_time, compact=True)
    return label + " " + time if time else label



def series_sort_key(series: DicomSeriesRecord):
    """Keep MR subgroups in acquisition order, independent of their hashed UID."""
    number = series.series_number if series.series_number is not None else 1_000_000
    if series.modality.upper() != "MR" or not series.instances:
        return number, series.series_instance_uid, ()
    instance = series.instances[0]
    params = instance.mr_parameters
    if params is None:
        return number, instance.series_instance_uid, ((), series.series_instance_uid)
    def numeric(value):
        return (value is None, value if value is not None else 0)
    dimensions = (numeric(params.temporal_position), numeric(params.echo_number),
                  numeric(params.echo_time), numeric(params.b_value),
                  params.component, params.diffusion_direction, params.stack_id,
                  instance.mr_dimension_indices)
    return number, instance.series_instance_uid, (dimensions, series.series_instance_uid)


def mr_group_labels(records):
    """Label MR splits in sidebar order, scoped to one patient, study and acquisition."""
    siblings = {}
    for record in records:
        if record.modality.upper() == "MR" and record.instances:
            source = record.instances[0].series_instance_uid
            if source:
                study = record.study_instance_uid or record.series_instance_uid
                siblings.setdefault((patient_key(record), study, source), []).append(record)
    labels = {}
    for group in siblings.values():
        if len(group) < 2:
            continue
        group.sort(key=series_sort_key)
        # Compare only fields that vary across this source. A gradient, dimension,
        # or rounded floating-point value may still leave identical summaries.
        params = [record.instances[0].mr_parameters for record in group]
        parts = [[] for _ in group]
        for key, prefix in (("temporal_position", "t="), ("echo_time", "TE="),
                            ("b_value", "b="), ("component", ""), ("inversion_time", "TI="),
                            ("repetition_time", "TR=")):
            values = [getattr(p, key, None) for p in params]
            if len(set(values)) < 2:
                continue
            for fields, value in zip(parts, values):
                if value is not None and value != "":
                    fields.append(prefix + (f"{value:g}" if prefix else value))
        hints = [" · ".join(fields) for fields in parts]
        distinct = all(hints) and len(set(hints)) == len(group)
        for index, (record, hint) in enumerate(zip(group, hints), 1):
            labels[record.series_instance_uid] = (_msg("series.mrGroup", index=index), hint if distinct else "")
    return labels


def build_sidebar_rows(records, query: str, collapsed: set[str], thumbnails: dict[str, str], *, mr_labels=None):
    patients = {}
    for series in records:
        key = patient_key(series)
        patient = patients.setdefault(key, {"series": series, "studies": {}})
        study_uid = series.study_instance_uid or series.series_instance_uid
        patient["studies"].setdefault(study_uid, []).append(series)
    query = query.strip().casefold()
    rows = []

    def row(kind, key, label, **kwargs):
        return dict(kind=kind, key=key, label=label, subtitle="", seriesInstanceUid="",
                    modality="", thumbnailUrl="", dicomFileCount=0, frameCount=0, clipCount=0, countLabel="", shortCountLabel="",
                    supports4D=False, expanded=True, **kwargs)

    for key, patient in sorted(patients.items(), key=lambda entry: (
        entry[1]["series"].patient_name.casefold(), entry[1]["series"].patient_id, entry[0])):
        first = patient["series"]
        if query and not any(query in f"{s.patient_name} {s.patient_id}".casefold()
                             for study in patient["studies"].values() for s in study):
            continue
        expanded = bool(query) or key not in collapsed
        item = row("patient", key, first.patient_name or _msg('text.0258'))
        item.update(subtitle=first.patient_id, expanded=expanded)
        rows.append(item)
        if not expanded:
            continue
        for study_uid, series_list in sorted(patient["studies"].items(), key=lambda entry: (
            entry[1][0].study_date, entry[1][0].study_time, entry[0]), reverse=True):
            first_series = series_list[0]
            study_key = key + "/study-" + study_uid
            expanded = bool(query) or study_key not in collapsed
            item = row("study", study_key, study_label(first_series))
            item.update(subtitle=first_series.study_description, expanded=expanded)
            rows.append(item)
            if not expanded:
                continue
            ordered = sorted(series_list, key=series_sort_key)
            group_labels = mr_group_labels(ordered) if mr_labels is None else mr_labels
            for series in ordered:
                item = row("series", series.series_instance_uid, series.series_description or _msg('text.0259'))
                frames = sum(1 if i.frame_index is not None else max(1, i.number_of_frames) for i in series.instances)
                files = len({i.path for i in series.instances})
                facts = series.instances[0].image_facts if series.instances else None
                modality = presentation_label(facts) if facts else series.modality
                stills = bool(facts and not facts.reason and all(
                    i.image_facts and i.image_facts.frame_count == 1 for i in series.instances))
                label = _msg("basic.stills", count=files) if stills else ""
                clips = clip_index(series).clips
                if clips:
                    frames = sum(len(c.positions) for c in clips if not c.reason)
                    label = _msg("basic.clips", clips=len(clips), frames=frames)
                item.update(
                    seriesInstanceUid=series.series_instance_uid,
                    seriesNumber=series.series_number if series.series_number is not None else -1,
                    modality=modality,
                    subtitle=" · ".join(filter(None, [modality,
                        f"Series {series.series_number}" if series.series_number is not None else ""])),
                    thumbnailUrl=thumbnails.get(series.series_instance_uid, ""),
                    dicomFileCount=files, frameCount=frames, clipCount=len(clips),
                    countLabel=label or _msg("series.frameFileCount", frames=frames, files=files),
                    shortCountLabel=label or _msg("series.shortFrameFileCount", frames=frames, files=files),
                    supports4D=series.supports_four_d and not original_only_reason(series),
                )
                if series.series_instance_uid in group_labels:
                    name, hint = group_labels[series.series_instance_uid]
                    item.update(groupName=name, groupHint=hint)
                    item["subtitle"] += " · " + name
                rows.append(item)
    return rows
