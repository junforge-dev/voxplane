"""Compatibility alias to isotome_core.nrrd_exchange."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.nrrd_exchange")
