"""Compatibility alias to isotome_ai.totalsegmentator_bridge."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.totalsegmentator_bridge")
