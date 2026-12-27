"""PET display intent and committed state, shared by every PET layer in a tab."""
from dataclasses import dataclass, replace
from math import floor, isfinite, log10

from PySide6.QtCore import QObject, Signal

from voxplane.i18n import message as _msg
from voxplane.model import PixelValueMeta, WindowLevel


def pet_unit_label(meta, option):
    if option.unit_id == "source" and meta.source_unit:
        return _msg("pet.sourceUnit", unit=meta.source_unit)
    return option.label


@dataclass(frozen=True)
class PetDisplayState:
    meta: PixelValueMeta
    upper: float
    control: float
    presets: tuple[float, ...]

    @property
    def window(self):
        return WindowLevel(self.upper / 2, self.upper)

    @property
    def minimum(self):
        return 0.01 if self.meta.is_suv else 0.001


class PetDisplayController(QObject):
    changed = Signal()
    invalidated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.applied: PetDisplayState | None = None
        self.target: PetDisplayState | None = None
        self.baseline: PetDisplayState | None = None
        self._default_window_target: PetDisplayState | None = None
        self.color_map = "grayscale"

    @property
    def visible(self):
        if self.applied and self.target and self.applied.meta.unit_id == self.target.meta.unit_id:
            return self.target
        return self.applied

    @property
    def pending(self):
        return bool(self.applied and self.target and
                    self.applied.meta.unit_id != self.target.meta.unit_id)

    @property
    def request_window(self):
        if self.target is None or self.target is self._default_window_target:
            return None
        return self.target.window

    def accept(self, meta, window):
        upper = max(window.center + window.width / 2, 0.01 if meta.is_suv else 0.001)
        state = self.target
        if state is None or state.meta.unit_id != meta.unit_id or state is self._default_window_target:
            magnitude = 10 ** floor(log10(max(upper, 0.001)))
            presets = ((5., 10., 20., 30., 40.) if meta.is_suv else
                       tuple(x * magnitude for x in (0.5, 1, 2, 3, 4, 5, 10)))
            control = max(30., upper) if meta.is_suv else next(x for x in presets if x >= upper)
            state = PetDisplayState(meta, upper, control, presets)
        else:
            # Keep valid reference factors for display thresholds. An unavailable
            # option carries no calibration to reuse when it becomes available.
            previous = {option.unit_id: option for option in state.meta.unit_options if option.available}
            options = tuple(replace(previous.get(option.unit_id, option), available=option.available,
                                    warning=option.warning) for option in meta.unit_options)
            state = replace(state, upper=upper, control=max(state.control, upper),
                            meta=replace(state.meta, unit=meta.unit, source_unit=meta.source_unit, suv_type=meta.suv_type,
                                         quantification=meta.quantification, warning=meta.warning,
                                         unit_options=options))
        self.applied = self.target = state
        self._default_window_target = None
        if self.baseline is None:
            self.baseline = state
        self.changed.emit()

    def fail(self):
        self.target = self.applied
        self._default_window_target = None
        self.changed.emit()

    def _set(self, state, *, use_default_window=False):
        if state == self.target:
            self.changed.emit()  # restore clamped text fields, even on a no-op
            return
        self.target = state
        self._default_window_target = state if use_default_window else None
        self.changed.emit()
        self.invalidated.emit()

    def set_upper(self, value):
        if self.target is None or self.pending or not isfinite(value):
            return
        self._set(replace(self.target, upper=min(max(value, self.target.minimum), self.target.control)))

    def set_control(self, value):
        if self.target is None or self.pending or not isfinite(value) or value <= 0:
            return
        control = max(value, self.target.minimum)
        self._set(replace(self.target, control=control, upper=min(self.target.upper, control)))

    def set_unit(self, unit_id):
        state = self.target
        if state is None or state.meta.unit_id == unit_id:
            return
        option = next((o for o in state.meta.unit_options if o.unit_id == unit_id and o.available), None)
        if option is None:
            return
        ratio = option.scale_from_source / state.meta.scale_from_source
        option_offset = getattr(option, "offset_from_source", 0.0)
        offset = option_offset - getattr(state.meta, "offset_from_source", 0.0) * ratio
        meta = replace(state.meta, unit=option.unit, unit_id=option.unit_id,
                       scale_from_source=option.scale_from_source,
                       suv_type="BW" if unit_id == "suvbw" else None)
        if hasattr(meta, "offset_from_source"):
            meta = replace(meta, offset_from_source=option_offset)
        if ratio < 0:
            # Upper-tail windowing cannot preserve a threshold when the order reverses.
            if state is self._default_window_target and self.applied and self.applied.meta.unit_id == unit_id:
                self._set(self.applied)
            else:
                self._set(replace(state, meta=meta), use_default_window=True)
            return
        minimum = 0.01 if meta.is_suv else 0.001
        self._set(PetDisplayState(meta, max(minimum, state.upper * ratio + offset),
                                 max(minimum, state.control * ratio + offset),
                                 tuple(max(minimum, p * ratio + offset) for p in state.presets)))

    def reset(self):
        if self.baseline is None or self.target is None:
            return
        available = {o.unit_id for o in self.target.meta.unit_options if o.available}
        if self.baseline.meta.unit_id not in available and available:
            return
        self._set(self.baseline)
