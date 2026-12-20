"""Formatting shared by the viewport, results and reports."""
from math import isfinite
from numbers import Real

from voxplane.core.measurement_format import format_measurement


def format_length_mm(value, places, *, missing="—"):
    """Retain a positive length if the selected precision would show zero."""
    text = format_measurement(value, places, missing=missing)
    if (isinstance(value, Real) and not isinstance(value, bool)
            and isfinite(value) and value > 0 and float(text) == 0):
        return f"{value:.3g}"
    return text
