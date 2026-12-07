"""Compatibility alias to radforge_core.mr_frames."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.mr_frames")
