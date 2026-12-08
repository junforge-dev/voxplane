"""Compatibility alias to isotome_core.bead_mtf."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.bead_mtf")
