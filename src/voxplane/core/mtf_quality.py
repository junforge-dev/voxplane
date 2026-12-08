"""Compatibility alias to isotome_core.mtf_quality."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.mtf_quality")
