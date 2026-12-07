"""Compatibility alias to radforge_core.model.interaction."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.model.interaction")
