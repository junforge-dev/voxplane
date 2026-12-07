"""Compatibility alias to radforge_core.local_import."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.local_import")
