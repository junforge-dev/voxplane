"""Compatibility alias to radforge_core.model.render_models."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.model.render_models")
