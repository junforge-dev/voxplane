"""Independent SUVbw definition for audit fixtures with explicit START correction.

Deliberately refuses ambiguous metadata; this is not a second product converter.
"""
from datetime import datetime, timedelta
import math
import re

import numpy as np


def uniform_pet_reference(frames, planes):
    """Sample independent physical profiles at equal distances between end centers."""
    y_axis, x_axis, _ = planes[0].T
    normal = np.cross(x_axis, y_axis)
    normal /= np.linalg.norm(normal)
    distance = planes[:, :, 2] @ normal
    order = np.argsort(distance)
    distance = distance[order]
    if not np.all(np.diff(distance) > 0):
        raise ValueError("Non-increasing PET source positions")
    planes = planes[order]
    origins = planes[:, :, 2]
    step = np.linspace(distance[0], distance[-1], len(distance))
    target = np.linspace(origins[0], origins[-1], len(origins))
    # An in-plane shift or a rotation cannot be explained by axial sampling.
    correction = (step - distance)[:, None] * normal
    np.testing.assert_allclose(origins + correction, target, rtol=0, atol=.001)
    np.testing.assert_allclose(planes[:, :, :2], np.broadcast_to(planes[0, :, :2],
                               (len(planes), 3, 2)), rtol=0, atol=1e-6)
    deviation = float(np.max(np.abs(step - distance)))
    expected = frames[order]
    if deviation > 1e-8:
        # Use numpy's 1D interpolator, separately down each detector column.
        # Retain exact acquired centers bordering a NaN padding plane.
        exact = np.abs(step - distance) <= 1e-8
        step[exact] = distance[exact]
        profiles = expected.reshape(len(expected), -1).T
        expected = np.stack([np.interp(step, distance, p) for p in profiles], axis=1)
        expected = expected.reshape(frames.shape)
    return expected, target, order, deviation


def _instant(text):
    """The audit covers full precision local clocks, including fractional seconds."""
    if not re.fullmatch(r"[0-9]{14}(?:\.[0-9]{1,6})?", text):
        raise ValueError('Reference requires second precision on a common local clock')
    return datetime.strptime(text, '%Y%m%d%H%M%S' + ('.%f' if '.' in text else ''))


def _reference(ds):
    if str(ds.Units) == 'GML' and str(getattr(ds, 'SUVType', 'BW')) == 'BW':
        return None
    if str(ds.Units) != 'BQML' or str(ds.DecayCorrection) != 'START':
        raise ValueError('Reference covers BQML, decay corrected to acquisition start only')
    info, = ds.RadiopharmaceuticalInformationSequence
    weight = float(ds.PatientWeight)
    dose = float(info.RadionuclideTotalDose)
    half_life = float(info.RadionuclideHalfLife)
    if not all(math.isfinite(x) and x > 0 for x in (weight, dose, half_life)):
        raise ValueError('Missing or invalid SUVbw metadata')
    acquired = _instant(str(getattr(ds, 'AcquisitionDateTime', '') or
                            (str(ds.AcquisitionDate) + str(ds.AcquisitionTime))))
    # QIBA, SUV vendor-neutral pseudocode (2018). A bed can be acquired
    # minutes after the shared START reference. Do not guess vendor clocks.
    start = _instant(str(ds.SeriesDate) + str(ds.SeriesTime))
    if start > acquired:
        raise ValueError('Series reference later than acquisition is outside this audit')
    injection = str(getattr(info, 'RadiopharmaceuticalStartDateTime', ''))
    if injection:
        injected = _instant(injection)
    else:
        injected = _instant(start.strftime('%Y%m%d') + str(info.RadiopharmaceuticalStartTime))
        if injected > start:
            injected -= timedelta(days=1)
    if injected > start:
        raise ValueError('Injection is after the reference time')
    return start, injected, weight, dose, half_life, str(getattr(ds, 'TimezoneOffsetFromUTC', ''))


def series_suvbw_factor(datasets):
    references = {_reference(ds) for ds in datasets}
    if len(references) != 1:
        raise ValueError('Missing or inconsistent SUVbw reference across beds')
    reference = references.pop()
    if reference is None:
        return 1.
    start, injected, weight, dose, half_life, _ = reference
    return weight * 1000 / dose * 2 ** ((start - injected).total_seconds() / half_life)


def suvbw_factor(ds):
    return series_suvbw_factor([ds])
