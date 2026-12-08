"""Compatibility alias to isotome_ai.model_download."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.model_download")
