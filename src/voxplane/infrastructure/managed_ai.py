"""Compatibility alias to radforge_ai.managed_ai."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.managed_ai")
