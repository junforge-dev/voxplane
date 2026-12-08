"""Compatibility alias to isotome_core.pixel_codecs."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.pixel_codecs")
