"""Compatibility alias to isotome_core.render_cancellation."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.render_cancellation")
