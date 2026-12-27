"""Intensity labels allowed on anonymous measurement and research reports."""
from isotome_core.pet_quantification import PET_UNIT_LABELS
from isotome_core.pixel_calibration import report_unit_code


# Supplement the kernel's exact coded units with native and display labels.
# Never trim, case-fold or strip a multiplier. A suffix can include private
# text, and mBq and MBq describe different scales.
_DISPLAY_UNITS = frozenset({
    "HU", "OD", "MGML", "PCT", "10*23/mL", "ml/100ml/s",
    "10^-2MGML", "10^-2 Z_EFF", "10^-2Z_EFF", "10^-2ED", "10^-3EDW", "10^-1 PCT", "10^-1PCT",
    "mm", "mm/s", "cm/s", "mm²/s", "mm2/s", "mm^2/s", "ADC", "Hz", "s-1",
    "Gy", "mGy", "cGy", "µGy", "μGy",
    "g/ml", "g/mL", "Bq/ml", "Bq/mL", "kBq/mL", "MBq/ml", "MBq/mL", "mBq/ml", "mBq/mL",
    "BQML", "GML", "CNTS", "CPS", "counts", "counts/s", "SUV", "SUVBW", "SUVbw", "SUVlbm",
    "SUVbsa", "SUVibw", "SUL", *PET_UNIT_LABELS.values(),
    "1", "%", "AU", "US", "UNSPECIFIED", "stored value",
})


def anonymous_unit(unit: str | None, *, withheld: str = "UNIT_WITHHELD") -> str:
    """Redact untrusted labels without changing intensity values or implying a conversion."""
    if unit is None:
        return ""
    if isinstance(unit, str):
        label = str(unit)  # Do not pass a translatable string subclass to the formatter.
        if not label or label in _DISPLAY_UNITS or report_unit_code(label) is not None:
            return label
    return withheld
