"""Compatibility alias to isotome_core.presets.window."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.presets.window")
