"""Compatibility alias to radforge_core.measurement_format."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.measurement_format")
