"""Compatibility alias to radforge_core.freehand_roi."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.freehand_roi")
