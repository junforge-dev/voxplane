"""Compatibility alias to radforge_core.pixel_codecs."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.pixel_codecs")
