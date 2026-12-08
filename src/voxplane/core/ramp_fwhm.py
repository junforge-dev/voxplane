"""Compatibility alias to isotome_core.ramp_fwhm."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.ramp_fwhm")
