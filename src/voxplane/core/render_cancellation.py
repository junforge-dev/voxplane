"""Compatibility alias to radforge_core.render_cancellation."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.render_cancellation")
