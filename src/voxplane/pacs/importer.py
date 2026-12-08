"""Compatibility alias to isotome_pacs.importer."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_pacs.importer")
