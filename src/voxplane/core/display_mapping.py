"""Compatibility alias to isotome_core.display_mapping."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.display_mapping")
