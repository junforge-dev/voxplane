"""Compatibility alias to radforge_core.utils."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.utils")
