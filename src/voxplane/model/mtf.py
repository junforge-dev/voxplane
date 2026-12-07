"""Compatibility alias to radforge_core.model.mtf."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.model.mtf")
