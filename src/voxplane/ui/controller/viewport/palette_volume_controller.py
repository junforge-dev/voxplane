"""PET-only and fusion volumes have independent color-map choices."""
from PySide6.QtCore import Property, Signal, Slot

from voxplane.core.pseudocolor import COLOR_MAP_SPECS
from .volume_viewport_controller import VolumeViewportController


class PaletteVolumeController(VolumeViewportController):
    paletteChanged = Signal()

    def _init_palette(self, key):
        self._palette_key = key
        self._reset_palette()
        self._tools.settingsController.colorMapDefaultsChanged.connect(self._palette_defaults_changed)

    def _reset_palette(self):
        self._follow_palette = True
        self._palette = self._tools.settingsController.section("colormap")[self._palette_key]
        self.paletteChanged.emit()

    @Slot(object)
    def _palette_defaults_changed(self, changes):
        if self._follow_palette and self._palette_key in changes and not self._disposed:
            self._palette = changes[self._palette_key]
            self.paletteChanged.emit()

    @Property(bool, notify=paletteChanged)
    def colorMapFollowsDefault(self):
        return self._follow_palette

    @Slot()
    def followColorMap(self):
        if not self._disposed:
            self._reset_palette()

    @Slot(str)
    def setPetPalette(self, value):
        if not self._disposed and value in COLOR_MAP_SPECS:
            self._follow_palette = False
            self._palette = value
            self.paletteChanged.emit()

    def restore_volume_palette(self, record):
        if record.get("colorMapFollowsDefault", "_palette" not in record) is True:
            self._reset_palette()
        else:
            self.setPetPalette(record["_palette"])
