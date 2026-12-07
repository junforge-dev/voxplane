"""Compatibility alias to radforge_core.segmentation_import."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.segmentation_import")
