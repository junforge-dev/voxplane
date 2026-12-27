"""Desktop view policy. Keep source metadata separate from display privileges."""
from dataclasses import dataclass, fields
from math import isfinite

from voxplane.model import DicomInstanceMeta, DicomSeriesRecord, PixelSpacing


def incomplete_series(series) -> bool:
    return bool(getattr(series, "unreadable_instances", ()))


@dataclass(frozen=True, slots=True)
class ScanPreview(DicomSeriesRecord):
    """A provisional record shares all source frames but cannot define a grid."""
    # Also retain the conservative marker with older scanner builds.
    unreadable_instances: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_record(cls, record):
        return cls(**{f.name: getattr(record, f.name) for f in fields(DicomSeriesRecord)})


def original_only_reason(series) -> str:
    if incomplete_series(series):
        if ("", "") in series.unreadable_instances:
            return "import.unverifiedSeries"
        return "import.incompleteSeries"
    # A partial record may still have readable, mutually consistent headers.
    # A malformed qualifier on an individual image cannot authorize a volume.
    if (getattr(series, "patient_id_scope", ()) is None
            and any(i.patient_id_scope is None for i in series.instances)):
        return "import.invalidPatientAuthority"
    return "import.scanPreview" if isinstance(series, ScanPreview) else ""


@dataclass(frozen=True, slots=True)
class ViewCapabilities:
    modality: str
    presentation_only: bool = False
    reason: str = ""
    partial: bool = False
    original_only_reason: str = ""
    volume_reason: str = ""

    def permits(self, view: str) -> bool:
        if self.original_only_reason and view not in ("2d", "tag"):
            return False
        if self.volume_reason and view not in ("2d", "tag", "montage", "compare2d"):
            return False
        if not self.presentation_only or view == "tag":
            return True
        return not self.reason and (view == "2d" or (view in ("montage", "compare2d") and not self.partial))

    def permits_tab(self, view: str) -> bool:
        # A color decoder error still belongs in the failed 2D tab even when
        # detected at scan time. Do not authorize rendering, comparison or export.
        return self.permits(view) or (view == "2d" and self.reason == "viewer.colorEncodingUnsupported")

    def error(self, view: str) -> str:
        if self.permits(view):
            return ""
        if self.original_only_reason and view != "2d":
            return self.original_only_reason
        return self.volume_reason or self.reason or ("basic.partial" if self.partial else "basic.twoDOnly")


def presentation_label(facts) -> str:
    """Disclose both verified codes when the device differs from the storage type."""
    if (facts.kind, facts.modality) in (("XA", "RF"), ("CT", "XA"), ("CT", "RF")):
        return f"{facts.kind}/{facts.modality}"
    return facts.kind


def view_capabilities(series: DicomSeriesRecord) -> ViewCapabilities:
    """Keep an inspectable failed object without losing other images in its series."""
    facts = [item.image_facts for item in series.instances if item.image_facts]
    if not facts:
        from voxplane.core.volume_manager import fallback_volume_issue
        return ViewCapabilities(series.modality, original_only_reason=original_only_reason(series),
                                volume_reason=fallback_volume_issue(series))
    kinds = {presentation_label(f) for f in facts}
    mixed = len(facts) != len(series.instances) or len(kinds) != 1
    blocked = [f.reason for f in facts if f.reason]
    return ViewCapabilities("OT" if mixed else presentation_label(facts[0]), True,
                            blocked[0] if len(blocked) == len(series.instances) else "",
                            mixed or bool(blocked), original_only_reason=original_only_reason(series))


def can_attempt_2d(series: DicomSeriesRecord) -> bool:
    """Exclude known failures without decoding pixels or granting new permissions."""
    from voxplane.core.ct import ct_view_error
    from voxplane.core.mr import mr_view_error
    if not series.instances:
        return False
    caps = view_capabilities(series)
    if caps.presentation_only:
        return caps.permits("2d")
    return not (series.pet_2d_support_error or ct_view_error(series, "2d") or mr_view_error(series, "2d"))


def can_reopen_stack(series: DicomSeriesRecord, view: str) -> bool:
    """Apply the same entry checks to refreshed and saved stack views."""
    if view == "compare2d":
        from voxplane.core.compare import supports_compare
        return supports_compare(series)
    if view in ("2d", "montage"):
        return view_capabilities(series).permits_tab(view)
    return True


def physical_spacing(item: DicomInstanceMeta) -> PixelSpacing | None:
    """Only a reliable patient-plane scale can authorize new physical measurements."""
    spacing = item.pixel_spacing
    facts = item.image_facts
    if spacing is None or (facts and not facts.calibrated):
        return None
    return spacing if all(isfinite(v) and v > 0 for v in (spacing.row, spacing.column)) else None


def permits_measurement_result(item: DicomInstanceMeta) -> bool:
    """Historic annotations remain readable even when their scale is no longer verified."""
    facts = item.image_facts
    return not facts or (not facts.reason and physical_spacing(item) is not None)


def display_spacing(item: DicomInstanceMeta) -> PixelSpacing:
    """Grid for rendering and source coordinates, never permission to measure."""
    # Preserve existing coordinate keys for annotations on legacy uncalibrated images.
    spacing = item.pixel_spacing
    if spacing and all(isfinite(v) and v > 0 for v in (spacing.row, spacing.column)):
        return spacing
    return PixelSpacing(item.image_facts.pixel_aspect if item.image_facts else 1., 1.)


def pixel_notice(records) -> str:
    """Consider every source in scope, including files outside the current viewport."""
    return source_pixel_notice(item for series in records for item in series.instances)


def source_pixel_notice(instances) -> str:
    from voxplane.i18n import message
    flags = set()
    identifiable = derived = mask = planar = presentation = False
    for item in instances:
        facts = getattr(item, "image_facts", None)
        if facts:
            presentation = True
            identifiable |= facts.recognizable
            derived |= facts.kind in ("XA", "RF") and facts.derived
            mask |= facts.has_mask_operation or facts.subtraction_requested
            planar |= facts.planar_rgb_capture
            flags.add(facts.burned_in)
        else:
            identifiable |= getattr(item, "recognizable_visual_features", False)
            flags.add(getattr(item, "burned_in_annotation", ""))
    # For ordinary stacks keep the standard review reminder, unless a source
    # explicitly flags an export blocker. Mixed scopes must include all files.
    if not presentation and not identifiable and "YES" not in flags:
        return ""
    notices = []
    if derived:
        notices.append(message("cine.includesDerived"))
    if mask:
        notices.append(message("cine.notSubtracted"))
    if planar:
        notices.append(message("basic.checkPlanarRgb"))
    if identifiable:
        notices.append(message("basic.recognizable"))
    if "YES" in flags:
        notices.append(message("basic.burnedYes"))
    elif not identifiable:
        notices.append(message("basic.burnedNo" if flags == {"NO"} else "basic.burnedUnknown"))
    # Keep Message objects intact for the live language switch in both export panels.
    result = notices[0]
    for notice in notices[1:]:
        result = result + "\n" + notice
    return result
