"""Compatibility alias to radforge_core.nrrd_exchange."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.nrrd_exchange")
