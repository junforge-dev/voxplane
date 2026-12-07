"""Compatibility alias to radforge_core.cpr_session."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.cpr_session")
