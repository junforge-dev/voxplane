"""Compatibility alias to isotome_ai.nodule_detection."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.nodule_detection")
