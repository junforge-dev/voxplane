"""Compatibility alias to isotome_core.utils."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.utils")
