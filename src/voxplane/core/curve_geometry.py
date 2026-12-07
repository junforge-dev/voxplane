"""Compatibility alias to radforge_core.curve_geometry."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.curve_geometry")
