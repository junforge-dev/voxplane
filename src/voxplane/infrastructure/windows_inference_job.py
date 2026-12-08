"""Compatibility alias to isotome_ai.windows_inference_job."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.windows_inference_job")
