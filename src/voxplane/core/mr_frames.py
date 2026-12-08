"""Compatibility alias to isotome_core.mr_frames."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.mr_frames")
