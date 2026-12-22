"""Formatting shared by the viewport, results and reports."""
from math import cos, isfinite, radians, sqrt
from numbers import Real
from typing import Sequence

from voxplane.core.measurement_format import format_measurement


def format_length_mm(value, places, *, missing="—"):
    """Retain a positive length if the selected precision would show zero."""
    text = format_measurement(value, places, missing=missing)
    if (isinstance(value, Real) and not isinstance(value, bool)
            and isfinite(value) and value > 0 and float(text) == 0):
        return f"{value:.3g}"
    return text


_PLANE_NAMES_BY_AXIS = ("Sagittal", "Coronal", "Axial")
_POSITION_LABELS_BY_AXIS = (
    ("L", "R"),
    ("P", "A"),
    ("S", "I"),
)


def plane_position(
    image_position_patient: Sequence[float] | None,
    image_orientation_patient: Sequence[float] | None,
) -> tuple[str, str, float] | None:
    """Return the plane and its distance from the LPS origin along the unit normal."""
    if (
        image_position_patient is None
        or image_orientation_patient is None
        or len(image_position_patient) != 3
        or len(image_orientation_patient) != 6
    ):
        return None

    position = tuple(float(value) for value in image_position_patient)
    orientation = tuple(
        float(value) for value in image_orientation_patient
    )
    if not all(isfinite(value) for value in (*position, *orientation)):
        return None

    column = orientation[:3]
    row = orientation[3:]
    normal = (
        column[1] * row[2] - column[2] * row[1],
        column[2] * row[0] - column[0] * row[2],
        column[0] * row[1] - column[1] * row[0],
    )
    normal_length = sqrt(sum(value * value for value in normal))
    if not isfinite(normal_length) or normal_length <= 1e-12:
        return None

    normal = tuple(value / normal_length for value in normal)
    dominant_axis = max(range(3), key=lambda index: abs(normal[index]))
    if normal[dominant_axis] < 0.0:
        normal = tuple(-value for value in normal)

    signed_distance = sum(
        position[index] * normal[index]
        for index in range(3)
    )
    if not isfinite(signed_distance):
        return None
    positive_label, negative_label = _POSITION_LABELS_BY_AXIS[
        dominant_axis
    ]
    direction_label = (
        positive_label if signed_distance >= 0.0 else negative_label
    )
    # Ignore direction-cosine rounding, but identify real oblique cuts.
    plane_name = (_PLANE_NAMES_BY_AXIS[dominant_axis]
                  if abs(normal[dominant_axis]) >= cos(radians(0.1)) else "Oblique")
    return plane_name, direction_label, abs(signed_distance)


def format_plane_distance(distance: float) -> str:
    """Keep the usual two places, retaining the third when it changes the value."""
    value = f"{distance:.3f}"
    return value[:-1] if value.endswith("0") else value


def format_slice_number(number, view_type, pose):
    """Keep the nearest sample number and distinguish intermediate MPR planes."""
    if (view_type not in ("axial", "sagittal", "coronal") or number is None
            or not isinstance(pose, (list, tuple)) or len(pose) < 11
            or any(type(v) not in (int, float) for v in pose[2:11])):
        return number
    try:
        location = plane_position(pose[2:5], pose[5:11])
    except OverflowError:
        return number
    if location is None:
        return number
    _, direction, distance = location
    return f"{number} · {direction} {format_plane_distance(distance)} mm"


def report_slice_number(row):
    return format_slice_number(row["slice"], row.get("_view_type"), row.get("_plane_pose"))
