"""Compatibility alias to isotome_core.volume_render_data."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.volume_render_data")
