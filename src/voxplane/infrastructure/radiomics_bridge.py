"""Compatibility alias to isotome_ai.radiomics_bridge."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.radiomics_bridge")
