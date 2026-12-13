"""Per-viewport palette intent, kept outside the shared imaging value types."""
from dataclasses import replace

from PySide6.QtCore import Property, Signal, Slot

from voxplane.core.color_maps import COLOR_MAPS
from voxplane.model import DisplayStyle
from ..viewport_controller import ViewportController


class PaletteViewportController(ViewportController):
    paletteSourceChanged = Signal()

    def _init_palette(self):
        self._palette_key = "pet" if self.viewport_config.series_meta.modality.upper() in ("PT", "PET") else "gray"
        self._follow_palette = True
        self._state = replace(self._state, display_style=self._default_style())
        # Linked views submit one batch through their owner.
        if hasattr(self, "owner"):
            self.owner.settingsChanged.connect(self.paletteSourceChanged)
        else:
            self.settingsController.colorMapDefaultsChanged.connect(self._palette_defaults_changed)

    def _default_style(self):
        name = self.settingsController.section("colormap")[self._palette_key]
        return DisplayStyle(name, COLOR_MAPS[name][1][0])

    @Property(bool, notify=paletteSourceChanged)
    def colorMapFollowsDefault(self):
        if hasattr(self, "owner"):
            return self.owner.fusionFollowsDefault if self.viewportRole == "fusion" else self.owner.petFollowsDefault
        return self._follow_palette

    def _set_palette_source(self, follow):
        if self._follow_palette != follow:
            self._follow_palette = follow
            self.paletteSourceChanged.emit()

    @Slot(object)
    def _palette_defaults_changed(self, changes):
        if self._follow_palette and self._palette_key in changes:
            self._update_palette(self._default_style())

    def _update_palette(self, style):
        if style == self._state.display_style:
            return
        self._state = replace(self._state, display_style=style)
        self._notify_palette()
        self.request_render()

    @Slot(str)
    def applyColorMap(self, name):
        if name in COLOR_MAPS and not getattr(self, "_disposed", False):
            # Choosing the current value is still an explicit override.
            self._set_palette_source(False)
            self._update_palette(DisplayStyle(name, COLOR_MAPS[name][1][0]))

    @Slot()
    def followColorMap(self):
        if hasattr(self, "owner"):
            if self.viewportRole != "ct":
                self.owner.followColorMap(self.viewportRole == "fusion")
            return
        self._set_palette_source(True)
        self._update_palette(self._default_style())

    def restore_palette(self, state):
        # Old image records stored a concrete style, with no source marker.
        # Preserve it even when today's default happens to be identical.
        self._set_palette_source(state.get("colorMapFollowsDefault") is True)
        if self._follow_palette:
            self._state = replace(self._state, display_style=self._default_style())
        self._notify_palette()
