"""Compatibility alias to isotome_core.dicom_tag_reader."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("isotome_core.dicom_tag_reader")
