"""Compatibility alias to isotome_core.ct."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.ct")
