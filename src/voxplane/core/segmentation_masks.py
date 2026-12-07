"""Compatibility alias to radforge_core.segmentation_masks."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.segmentation_masks")
