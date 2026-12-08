"""Compatibility alias to isotome_core.mpr_reslicer."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.mpr_reslicer")
