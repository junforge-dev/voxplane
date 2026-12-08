"""Compatibility alias to isotome_pacs.transport."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_pacs.transport")
