"""Compatibility alias to isotome_core.model.cpr."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.model.cpr")
