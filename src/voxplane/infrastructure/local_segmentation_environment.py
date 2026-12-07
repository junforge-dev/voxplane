"""Compatibility alias to radforge_ai.local_segmentation_environment."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.local_segmentation_environment")
