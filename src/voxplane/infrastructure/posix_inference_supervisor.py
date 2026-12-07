"""Compatibility alias to radforge_ai.posix_inference_supervisor."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.posix_inference_supervisor")
