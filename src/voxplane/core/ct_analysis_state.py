"""Compatibility alias to isotome_ai.ct_analysis_state."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.ct_analysis_state")
