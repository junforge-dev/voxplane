"""Compatibility alias to isotome_core.color_image."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.color_image")
