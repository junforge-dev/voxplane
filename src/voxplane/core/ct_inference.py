"""Compatibility alias to radforge_ai.ct_inference."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.ct_inference")
