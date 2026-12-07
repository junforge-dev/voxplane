"""Compatibility alias to radforge_core.mpr_reslicer."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.mpr_reslicer")
