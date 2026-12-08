"""Compatibility alias to isotome_core.model.water_qa."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.model.water_qa")
