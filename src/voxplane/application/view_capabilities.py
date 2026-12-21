"""Desktop view policy. Keep source metadata separate from display privileges."""
from dataclasses import dataclass
from math import isfinite

from voxplane.model import DicomInstanceMeta, DicomSeriesRecord, PixelSpacing


@dataclass(frozen=True, slots=True)
class ViewCapabilities:
    modality: str
    presentation_only: bool = False
    reason: str = ""
    partial: bool = False

    def permits(self, view: str) -> bool:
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
        return self.reason or ("basic.partial" if self.partial else "basic.twoDOnly")


def presentation_label(facts) -> str:
    """Disclose both verified codes when the device differs from the storage type."""
    if (facts.kind, facts.modality) in (("XA", "RF"), ("CT", "XA"), ("CT", "RF")):
        return f"{facts.kind}/{facts.modality}"
    return facts.kind


def view_capabilities(series: DicomSeriesRecord) -> ViewCapabilities:
    """Keep an inspectable failed object without losing other images in its series."""
    facts = [item.image_facts for item in series.instances if item.image_facts]
    if not facts:
        return ViewCapabilities(series.modality)
    kinds = {presentation_label(f) for f in facts}
    mixed = len(facts) != len(series.instances) or len(kinds) != 1
    blocked = [f.reason for f in facts if f.reason]
    return ViewCapabilities("OT" if mixed else presentation_label(facts[0]), True,
                            blocked[0] if len(blocked) == len(series.instances) else "",
                            mixed or bool(blocked))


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
