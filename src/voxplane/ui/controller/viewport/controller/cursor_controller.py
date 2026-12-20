import logging
import numpy as np

from PySide6.QtCore import QObject, Signal, Property, Slot

from voxplane.model import PixelValueMeta, ViewportConfig, PointerDisplayMeta
from voxplane.utils.utils import _display_number
logger = logging.getLogger(__name__)

class CursorController(QObject):

    cursorInfoChanged = Signal()

    def __init__(self,viewport_config:ViewportConfig, parent=None):
        super().__init__(parent)
        self.viewport_config = viewport_config
        self._pointer_meta: PointerDisplayMeta | None = None
        self._pending = False
        self._pixel_value_meta = PixelValueMeta(
            unit=(
                "HU"
                if (viewport_config.series_meta.modality.strip().upper() == "CT"
                    and viewport_config.series_meta.supports_ct_analysis)
                else ""
            )
        )

    def set_pixel_value_meta(self, meta: PixelValueMeta) -> None:
        if (
            not meta.unit
            and self.viewport_config.series_meta.modality.upper() == "CT"
            and self.viewport_config.series_meta.supports_ct_analysis
        ):
            meta = PixelValueMeta(unit="HU", source_unit="HU")
        if meta == self._pixel_value_meta:
            return
        self._pixel_value_meta = meta
        self.cursorInfoChanged.emit()

    def set_pending(self, pending: bool):
        # Keep the last pointer location for resampling after a stationary
        # wheel gesture. No displayed readout belongs to the target yet.
        if self._pending != pending:
            self._pending = pending
            if self._pointer_meta is not None:
                self.cursorInfoChanged.emit()

    @property
    def visible_pointer(self):
        return None if self._pending else self._pointer_meta

    def resample(self, pixels):
        pointer = self._pointer_meta
        if pointer is None:
            return
        col, row = int(pointer.pointer_x), int(pointer.pointer_y)
        if pixels is None or not (0 <= row < pixels.shape[0] and 0 <= col < pixels.shape[1]):
            self.clearPosition()
        elif np.isfinite(pixels[row, col]) or self.viewport_config.role == "fusion":
            self.updatePosition(col, row, float(pixels[row, col]))
        else:
            self.clearPosition()


    @Property('QVariantMap', notify=cursorInfoChanged)
    def cursorInfo(self) -> dict:
        pointer = self.visible_pointer

        if pointer is None:
            return {
                "inside": False,
                "x": "--",
                "y": "--",
                "value": "--",
                "unit": self._pixel_value_meta.unit if not self.viewport_config.series_meta.supports_ct_analysis else "",
                "label": self._value_label(),
            }

        modality = self.viewport_config.series_meta.modality.upper()
        value = pointer.pointer_value
        precision = 3 if modality in ("PT", "MR") else 1
        # Material maps and perfusion values can be many orders smaller
        # than HU. Never round a finite nonzero sample to a displayed zero.
        detail = ((modality == "CT" and self._pixel_value_meta.unit != "HU")
                  or (value is not None and 0 < abs(value) < .5 * 10 ** -precision))
        return {
            "inside": True,
            "x": _display_number(
                pointer.pointer_x,
                precision=0,
            ),
            "y": _display_number(
                pointer.pointer_y,
                precision=0,
            ),
            "value": (format(value, ".6g") if detail and value is not None and np.isfinite(value)
                      else _display_number(value, precision=precision)),
            "unit": self._pixel_value_meta.unit,
            "label": self._value_label(),
        }

    def _value_label(self) -> str:
        if self.viewport_config.series_meta.modality.upper() == "CT" and self._pixel_value_meta.unit == "a.u.":
            return "CT"
        if not self.viewport_config.series_meta.supports_ct_analysis:
            return "Value"
        return (
            "PET"
            if self.viewport_config.series_meta.modality.upper() == "PT"
            else "CT"
            if self.viewport_config.series_meta.modality.upper() == "CT"
            else "MR" if self.viewport_config.series_meta.modality.upper() == "MR"
            else "Value"
        )

    @Slot(float, float, float)
    def updatePosition(
        self,
        column: float,
        row: float,
        value: float,
    ) -> None:
        sample = PointerDisplayMeta(
            pointer_x=column,
            pointer_y=row,
            pointer_value=value
        )
        if sample == self._pointer_meta:
            return
        self._pointer_meta = sample
        self.cursorInfoChanged.emit()

    @Slot()
    def clearPosition(self) -> None:
        if self._pointer_meta is None:
            return
        self._pointer_meta = None
        self.cursorInfoChanged.emit()
