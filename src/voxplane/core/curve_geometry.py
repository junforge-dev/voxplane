"""Compatibility alias to isotome_core.curve_geometry."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.curve_geometry")
