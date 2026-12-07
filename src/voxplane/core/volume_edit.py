"""Compatibility alias to radforge_core.volume_edit."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.volume_edit")
