"""Compatibility alias to isotome_core.codec_check."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.codec_check")
