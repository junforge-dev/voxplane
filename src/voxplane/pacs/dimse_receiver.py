"""Compatibility alias to isotome_pacs.dimse_receiver."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_pacs.dimse_receiver")
