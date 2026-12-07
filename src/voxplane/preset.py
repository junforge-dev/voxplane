"""Compatibility alias to radforge_core.presets.window."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.presets.window")
