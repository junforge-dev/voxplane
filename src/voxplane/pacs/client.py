"""Compatibility alias to isotome_pacs.client."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_pacs.client")
