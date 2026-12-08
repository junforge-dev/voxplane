"""Compatibility alias to isotome_pacs.config."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_pacs.config")
