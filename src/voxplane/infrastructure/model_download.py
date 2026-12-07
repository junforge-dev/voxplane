"""Compatibility alias to radforge_ai.model_download."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.model_download")
