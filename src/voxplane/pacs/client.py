"""Compatibility alias to radforge_pacs.client."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_pacs.client")
