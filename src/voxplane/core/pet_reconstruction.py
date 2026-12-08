"""Compatibility alias to isotome_core.pet_reconstruction."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.pet_reconstruction")
