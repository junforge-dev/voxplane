"""Format source study dates and times without guessing missing components."""
from datetime import date
import re


def format_study_date(value: str) -> str:
    """Format a valid DICOM DA without guessing missing or invalid dates."""
    value = str(value or '').strip()
    if len(value) == 8 and value.isascii() and value.isdigit():
        try:
            date(int(value[:4]), int(value[4:6]), int(value[6:]))
        except ValueError:
            pass
        else:
            return f'{value[:4]}/{value[4:6]}/{value[6:]}'
    return ''


def format_study_time(value: str, *, compact=False) -> str:
    """Only omit fractions after validating the whole TM. Keep malformed details literal."""
    value = str(value or '').strip()
    match = re.fullmatch(r"([01][0-9]|2[0-3])(?:([0-5][0-9])(?:([0-5][0-9]|60)(\.[0-9]{1,6})?)?)?", value)
    if not match:
        return '' if compact else value
    time = ':'.join(part for part in match.groups()[:3] if part is not None)
    return time if compact else time + (match[4] or '')
