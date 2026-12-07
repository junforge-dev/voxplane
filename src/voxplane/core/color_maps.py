"""Compatibility alias to radforge_core.color_maps."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.color_maps")
