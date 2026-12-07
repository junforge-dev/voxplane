"""Compatibility alias to radforge_pacs.dimse_client."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_pacs.dimse_client")
