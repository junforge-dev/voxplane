"""Compatibility alias to isotome_core.model.dicom_types."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.model.dicom_types")
