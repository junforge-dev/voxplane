"""Compatibility alias to radforge_core.codec_check."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.codec_check")
