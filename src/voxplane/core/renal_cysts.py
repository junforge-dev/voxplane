"""Compatibility alias to radforge_ai.renal_cysts."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.renal_cysts")
