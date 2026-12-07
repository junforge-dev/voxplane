"""Compatibility alias to radforge_core.water_qa."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.water_qa")
