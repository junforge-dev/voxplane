"""Compatibility alias to radforge_ai.windows_inference_job."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.windows_inference_job")
