"""Compatibility alias to isotome_core.dicom_anonymizer."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.dicom_anonymizer")
