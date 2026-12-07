"""Compatibility alias to radforge_pacs.importer."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_pacs.importer")
