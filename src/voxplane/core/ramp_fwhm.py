"""Compatibility alias to radforge_core.ramp_fwhm."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.ramp_fwhm")
