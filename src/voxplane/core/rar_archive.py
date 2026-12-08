"""Compatibility alias to isotome_core.rar_archive."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.rar_archive")
