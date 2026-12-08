"""Compatibility alias to isotome_pacs.dimse_client."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_pacs.dimse_client")
