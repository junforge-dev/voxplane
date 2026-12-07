"""Compatibility alias to radforge_core.pet."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.pet")
