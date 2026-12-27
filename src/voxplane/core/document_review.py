"""Read-only, pixel-space document review. Never import a document as editable measurements."""

from collections import Counter
from dataclasses import dataclass
import math
from pathlib import Path

import numpy as np
import pydicom
from pydicom.uid import (
    Comprehensive3DSRStorage, ComprehensiveSRStorage, EnhancedSRStorage,
    GrayscaleSoftcopyPresentationStateStorage,
)

from voxplane.i18n import message as _msg
from isotome_core.patient_identity import is_linkable_uid, patient_id_scope


class DocumentReviewError(ValueError):
    """A localized explanation suitable for display in the import panel."""


@dataclass(frozen=True, slots=True)
class ReviewItem:
    kind: str
    index: int
    sop_uid: str
    rows: int
    columns: int
    points: tuple[tuple[float, float], ...]
    label: str
    display_label: str


def _points(graphic, image):
    """Convert DICOM pixel corners to the zero-based pixel centres used by the viewport."""
    raw = graphic.get("GraphicData", ())
    if not raw or len(raw) % 2 or len(raw) > 32768:
        return ()
    points = np.asarray(raw, dtype=float).reshape(-1, 2)
    if (not np.isfinite(points).all() or np.any(points < 0)
            or np.any(points > (image.columns, image.rows))):
        return ()
    shape = graphic.get("GraphicType")
    if shape in ("CIRCLE", "ELLIPSE"):
        if shape == "CIRCLE" and len(points) == 2:
            center = points[0]
            u = points[1] - center
            v = np.array([-u[1], u[0]])
        elif shape == "ELLIPSE" and len(points) == 4:
            center = points[:2].mean(axis=0)
            if not np.allclose(center, points[2:].mean(axis=0), atol=.001):
                return ()
            u, v = points[[0, 2]] - center
        else:
            return ()
        if not np.linalg.norm(u) or not np.linalg.norm(v):
            return ()
        angle = np.linspace(0., math.tau, 97)[:, None]
        points = center + np.cos(angle) * u + np.sin(angle) * v
    elif not ((shape == "POLYLINE" and len(points) >= 2) or (shape == "POINT" and len(points) == 1)):
        return ()
    return tuple(map(tuple, (points - .5).tolist()))


def _report_values(items):
    lines, display = [], []
    for item in items:
        if item.get("ValueType") != "NUM":
            continue
        for value in item.get("MeasuredValueSequence", ()):
            if not value.get("MeasurementUnitsCodeSequence") or not item.get("ConceptNameCodeSequence"):
                continue
            number = value.get("NumericValue")
            if number is None or not math.isfinite(float(number)):
                continue
            unit = value.MeasurementUnitsCodeSequence[0]
            code = unit.get("CodeValue", unit.get("CodeMeaning", ""))
            if unit.get("CodingSchemeDesignator") == "UCUM":
                code = {"[hnsf'U]": "HU", "mm2": "mm²", "mm3": "mm³", "deg": "°"}.get(code, code)
            name = item.ConceptNameCodeSequence[0].CodeMeaning
            lines.append(f"{name}  {number} {code}")
            # Significant digits keep small nonzero values visible in the panel.
            display.append(f"{name}  {float(number):.7g} {code}")
    return "\n".join(lines), "\n".join(display)


def _sr_items(report):
    """Only present measurements with one explicit IMAGE below one 2D region."""
    pending = [report]
    while pending:
        parent = pending.pop()
        children = parent.get("ContentSequence", ())
        pending.extend(reversed(children))
        regions = [child for child in children if child.get("ValueType") in ("SCOORD", "SCOORD3D")]
        if len(regions) != 1 or regions[0].ValueType != "SCOORD":
            continue
        region = regions[0]
        references = [ref for child in region.get("ContentSequence", ())
                      if child.get("ValueType") == "IMAGE" and child.get("RelationshipType") == "SELECTED FROM"
                      for ref in child.get("ReferencedSOPSequence", ())]
        if len(references) != 1:
            continue
        if parent.get("ValueType") == "NUM":
            values = [parent]
        elif (parent.get("ValueType") == "CONTAINER" and parent.get("ConceptNameCodeSequence")
              and parent.ConceptNameCodeSequence[0].get("CodeValue") == "125007"
              and parent.ConceptNameCodeSequence[0].get("CodingSchemeDesignator") == "DCM"):
            # A NUM with its own region will be visited separately.
            values = [c for c in children if c.get("RelationshipType") == "CONTAINS"
                      and not any(i.get("ValueType") in ("SCOORD", "SCOORD3D", "IMAGE")
                                  for i in c.get("ContentSequence", ()))]
        else:
            continue
        label, display = _report_values(values)
        if label:
            yield references[0], region, label, display


def _image_refs(images, sources):
    return {
        ref.ReferencedSOPInstanceUID: ref
        for ref in images
        if ref.get("ReferencedSOPInstanceUID") in sources and "ReferencedFrameNumber" not in ref
        and ref.get("ReferencedSOPClassUID") == sources[ref.ReferencedSOPInstanceUID][1].sop_class_uid
    }


def _sr_sources(report, sources):
    """When the report declares evidence, require a consistent enclosing study and series."""
    evidence = [study for key in ("CurrentRequestedProcedureEvidenceSequence", "PertinentOtherEvidenceSequence")
                for study in report.get(key, ())]
    if not evidence:
        return sources
    valid, conflicting = set(), set()
    for study in evidence:
        for group in study.get("ReferencedSeriesSequence", ()):
            for ref in group.get("ReferencedSOPSequence", ()):
                uid = ref.get("ReferencedSOPInstanceUID")
                if uid not in sources:
                    continue
                image = sources[uid][1]
                if (study.get("StudyInstanceUID") == image.study_instance_uid
                        and group.get("SeriesInstanceUID") == image.series_instance_uid
                        and _image_refs([ref], sources)):
                    valid.add(uid)
                else:
                    conflicting.add(uid)
    return {uid: sources[uid] for uid in valid - conflicting}


def _gsps_items(state, sources):
    """Keep original paths and text anchors. Do not apply presentation transforms to the stack."""
    scope = {}
    for group in state.get("ReferencedSeriesSequence", ()):
        refs = _image_refs(group.get("ReferencedImageSequence", ()), sources)
        scope.update((uid, ref) for uid, ref in refs.items()
                     if group.get("SeriesInstanceUID") == sources[uid][1].series_instance_uid)
    for annotation in state.get("GraphicAnnotationSequence", ()):
        if "ReferencedImageSequence" in annotation:
            refs = _image_refs(annotation.ReferencedImageSequence, sources)
            if "ReferencedSeriesSequence" in state:
                refs = {uid: ref for uid, ref in refs.items() if uid in scope}
        else:
            refs = scope
        # Text and graphics are independent in GSPS. Pair a unique endpoint
        # with a unique pixel anchor, never assume the sequences share order.
        graphics = [g for g in annotation.get("GraphicObjectSequence", ())
                    if g.get("GraphicAnnotationUnits") == "PIXEL" and g.get("GraphicDimensions") == 2
                    and len(g.get("GraphicData", ())) == 2 * g.get("NumberOfGraphicPoints", 0)
                    and g.get("NumberOfGraphicPoints") and g.get("GraphicType") in
                    ("POLYLINE", "POINT", "CIRCLE", "ELLIPSE")]
        texts = [(tuple(t.AnchorPoint), t.UnformattedTextValue) for t in annotation.get("TextObjectSequence", ())
                 if t.get("AnchorPointAnnotationUnits") == "PIXEL" and t.get("UnformattedTextValue")
                 and len(t.get("AnchorPoint", ())) == 2]
        ends = Counter(tuple(g.GraphicData[-2:]) for g in graphics)
        anchors = Counter(anchor for anchor, _ in texts)
        paired = {p: text for p, text in texts if ends[p] == anchors[p] == 1}
        for graphic in graphics:
            label = paired.get(tuple(graphic.GraphicData[-2:]), "")
            for ref in refs.values():
                yield ref, graphic, label, label
        for anchor, text in texts:
            if anchor not in paired:
                point = {"GraphicType": "POINT", "GraphicData": anchor}
                for ref in refs.values():
                    yield ref, point, text, text


def read_document(path, series, *, ambiguous=(), cancelled=lambda: False):
    """Read supported results for unique, classic single-frame SOP instances only."""
    if Path(path).stat().st_size > 32 * 1024 * 1024:
        raise DocumentReviewError(_msg("review.tooLarge"))
    ds = pydicom.dcmread(path, stop_before_pixels=True)
    scope = patient_id_scope(ds)
    name = str(ds.get("PatientName") or "")
    if (not all(is_linkable_uid(ds.get(key)) for key in ("StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID"))
            or ds.StudyInstanceUID != series.study_instance_uid
            or scope is None or scope != series.patient_id_scope
            or (name and series.patient_name and name != series.patient_name)
            or (ds.get("PatientID") and series.patient_id and ds.PatientID != series.patient_id)
            or (ds.get("IssuerOfPatientID") and series.patient_id_issuer
                and ds.IssuerOfPatientID != series.patient_id_issuer)):
        raise DocumentReviewError(_msg("review.noMatch"))
    # A series can contain inconsistent headers. Check the referenced slice
    # against both sources, even when one of them has no ID or issuer.
    patient_id = ds.get("PatientID") or series.patient_id
    name = name or series.patient_name
    issuer = ds.get("IssuerOfPatientID") or series.patient_id_issuer
    counts = Counter(item.sop_instance_uid for item in series.instances)
    sources = {
        item.sop_instance_uid: (index, item)
        for index, item in enumerate(series.instances)
        if is_linkable_uid(item.sop_instance_uid) and is_linkable_uid(item.series_instance_uid)
        and counts[item.sop_instance_uid] == 1 and item.sop_instance_uid not in ambiguous
        and item.number_of_frames == 1 and item.frame_index is None and item.rows and item.columns
        and item.study_instance_uid == ds.StudyInstanceUID
        and item.patient_id_scope == scope
        and (not name or not item.patient_name or name == item.patient_name)
        and (not patient_id or not item.patient_id or item.patient_id == patient_id)
        and (not issuer or not item.patient_id_issuer or item.patient_id_issuer == issuer)
    }
    if ds.get("SOPClassUID") == GrayscaleSoftcopyPresentationStateStorage:
        kind, items = "GSPS", _gsps_items(ds, sources)
    elif ds.get("SOPClassUID") in (EnhancedSRStorage, ComprehensiveSRStorage, Comprehensive3DSRStorage):
        sources = _sr_sources(ds, sources)
        kind, items = "SR", _sr_items(ds)
    else:
        raise DocumentReviewError(_msg("review.unsupported"))
    entries = []
    point_count = 0
    for ref, graphic, label, display in items:
        if cancelled():
            raise InterruptedError()
        if not _image_refs((ref,), sources):
            continue
        uid = ref.ReferencedSOPInstanceUID
        index, image = sources[uid]
        points = _points(graphic, image)
        if not points:
            continue
        point_count += len(points)
        if len(entries) >= 2048 or point_count > 250000 or len(label) > 4096:
            raise DocumentReviewError(_msg("review.tooLarge"))
        entries.append(ReviewItem(kind, index, uid, image.rows, image.columns, points, label.strip(), display.strip()))
    if not entries:
        raise DocumentReviewError(_msg("review.noMatch"))
    return tuple(sorted(entries, key=lambda item: item.index))
