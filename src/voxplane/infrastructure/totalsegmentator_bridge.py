"""Compatibility alias to radforge_ai.totalsegmentator_bridge."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.totalsegmentator_bridge")
