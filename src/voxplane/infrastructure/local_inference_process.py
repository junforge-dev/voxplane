"""Compatibility alias to isotome_ai.local_inference_process."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.local_inference_process")
