"""Compatibility alias to isotome_ai.managed_ai."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.managed_ai")
