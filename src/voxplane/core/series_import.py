"""Compatibility alias to radforge_core.series_import."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.series_import")
