"""Compatibility alias to isotome_core.patient_orientation."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.patient_orientation")
