"""Compatibility alias to radforge_ai.ai_tasks."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_ai.ai_tasks")
