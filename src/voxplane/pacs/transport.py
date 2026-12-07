"""Compatibility alias to radforge_pacs.transport."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_pacs.transport")
