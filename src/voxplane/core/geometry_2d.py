"""Compatibility alias to radforge_core.geometry_2d."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.geometry_2d")
