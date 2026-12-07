"""Compatibility alias to radforge_core.bead_mtf."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.bead_mtf")
