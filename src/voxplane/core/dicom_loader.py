"""Compatibility alias to isotome_core.dicom_loader."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.dicom_loader")
