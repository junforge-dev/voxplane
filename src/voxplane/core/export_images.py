"""Compatibility alias to voxplane.qt_export.export_images."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("voxplane.qt_export.export_images")
