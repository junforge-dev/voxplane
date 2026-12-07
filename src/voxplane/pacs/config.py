"""Compatibility alias to radforge_pacs.config."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_pacs.config")
