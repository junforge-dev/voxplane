"""Compatibility alias to radforge_core.cpr_reslicer."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.cpr_reslicer")
