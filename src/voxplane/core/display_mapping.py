"""Compatibility alias to radforge_core.display_mapping."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.display_mapping")
