"""Compatibility alias to radforge_core.mtf_quality."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.mtf_quality")
