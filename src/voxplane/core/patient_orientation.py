"""Compatibility alias to radforge_core.patient_orientation."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.patient_orientation")
