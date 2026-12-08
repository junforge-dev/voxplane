"""Compatibility alias to isotome_core.freehand_roi."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.freehand_roi")
