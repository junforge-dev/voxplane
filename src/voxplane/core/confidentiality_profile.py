"""Compatibility alias to isotome_core.confidentiality_profile."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.confidentiality_profile")
