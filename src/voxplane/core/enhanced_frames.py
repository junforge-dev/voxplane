"""Compatibility alias to isotome_core.enhanced_frames."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.enhanced_frames")
