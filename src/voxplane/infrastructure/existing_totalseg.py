"""Compatibility alias to isotome_ai.existing_totalseg."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.existing_totalseg")
