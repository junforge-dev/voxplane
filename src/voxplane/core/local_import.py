"""Compatibility alias to isotome_core.local_import."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.local_import")
