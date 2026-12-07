"""Compatibility alias to radforge_ai.nodule_detection."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.nodule_detection")
