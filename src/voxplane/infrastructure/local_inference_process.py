"""Compatibility alias to radforge_ai.local_inference_process."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.local_inference_process")
