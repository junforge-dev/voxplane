"""Compatibility alias to isotome_core.measurement_hit_test."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.measurement_hit_test")
