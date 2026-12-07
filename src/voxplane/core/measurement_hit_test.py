"""Compatibility alias to radforge_core.measurement_hit_test."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.measurement_hit_test")
