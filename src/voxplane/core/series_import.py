"""Compatibility alias to isotome_core.series_import."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.series_import")
