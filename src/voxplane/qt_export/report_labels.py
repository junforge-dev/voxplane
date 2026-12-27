"""Source labels allowed on anonymous measurement and research reports."""
from isotome_core.pet_quantification import PET_UNIT_LABELS
from isotome_core.pixel_calibration import report_unit_code


# DICOM CID 33 codes from the bundled pydicom 3.0.2 dictionary. Keep this
# closed list local so opening a report need not load the SR terminology.
_MODALITIES = frozenset({
    "AR", "ASMT", "AU", "BDUS", "BI", "BMD", "CFM", "CR", "CT", "CTPROTOCOL", "DG",
    "DMS", "DOC", "DX", "ECG", "EEG", "EMG", "EOG", "EPS", "ES", "FID", "GM",
    "HC", "HD", "IO", "IOL", "IVOCT", "IVUS", "KER", "KO", "LEN", "LS", "M3D",
    "MG", "MR", "NM", "OAM", "OCT", "OP", "OPM", "OPT", "OPTBSV", "OPTENF", "OPV",
    "OSS", "OT", "PA", "PLAN", "POS", "PR", "PT", "PX", "REG", "RESP", "RF",
    "RG", "RTDOSE", "RTIMAGE", "RTPLAN", "RTRECORD", "RTSTRUCT", "RWV", "SEG", "SM", "SMR", "SR",
    "SRF", "STAIN", "TEXTUREMAP", "TG", "US", "VA", "XA", "XC",
    "CBCT", "PET", "SC",  # Additional labels supported by the viewer.
})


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


def anonymous_unit(unit: str | None, *, pdf: bool = False) -> str:
    """Redact untrusted labels without changing intensity values or implying a conversion."""
    if unit is None:
        return ""
    if isinstance(unit, str):
        label = str(unit)  # Do not pass a translatable string subclass to the formatter.
        if not label or label in _DISPLAY_UNITS or report_unit_code(label) is not None:
            return label
    return "[unit withheld]" if pdf else "UNIT_WITHHELD"


def redact_report_labels(row: dict, *, pdf: bool = False) -> None:
    """Sanitize only the exported copy. Even a well-formed CS can be free text."""
    if "unit" in row:
        row["unit"] = anonymous_unit(row["unit"], pdf=pdf)
    code = row.get("modality")
    if code is not None:
        if isinstance(code, str) and (not code or str(code) in _MODALITIES):
            row["modality"] = str(code)
        else:
            row["modality"] = "[modality withheld]" if pdf else "MODALITY_WITHHELD"
