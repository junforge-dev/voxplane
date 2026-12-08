"""Compatibility alias to isotome_core.cpr_geometry."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.cpr_geometry")
