"""Compatibility alias to isotome_ai.ai_tasks."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_ai.ai_tasks")
