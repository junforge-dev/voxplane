"""Compatibility alias to radforge_core.dicom_anonymizer."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("radforge_core.dicom_anonymizer")
