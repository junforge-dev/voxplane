"""Compatibility alias to isotome_ai.posix_inference_supervisor."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.posix_inference_supervisor")
