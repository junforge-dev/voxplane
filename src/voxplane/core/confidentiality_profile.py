"""Compatibility alias to radforge_core.confidentiality_profile."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.confidentiality_profile")
