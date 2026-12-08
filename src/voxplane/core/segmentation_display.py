"""Compatibility alias to isotome_core.segmentation_display."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.segmentation_display")
