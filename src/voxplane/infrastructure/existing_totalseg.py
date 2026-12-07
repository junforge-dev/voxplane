"""Compatibility alias to radforge_ai.existing_totalseg."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.existing_totalseg")
