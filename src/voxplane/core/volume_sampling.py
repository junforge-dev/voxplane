"""Compatibility alias to isotome_core.volume_sampling."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.volume_sampling")
