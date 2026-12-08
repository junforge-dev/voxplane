"""Compatibility alias to isotome_core.geometry_2d."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.geometry_2d")
