"""Decode one frame of a representative instance into a small, detached QImage."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from voxplane.qt_export.export_images import frame_image


def read_series_thumbnail(path: Path, frame_index=None) -> QImage:
    import pydicom
    from voxplane.core.pixel_codecs import decode_pixels
    metadata = pydicom.dcmread(path, stop_before_pixels=True)
    from isotome_core.image_facts import check_presentation
    check_presentation(metadata)
    index = frame_index or 0
    pixels = decode_pixels(path, index=index, header=metadata)
    image = frame_image(pixels, metadata, index, thumbnail=frame_index is None)
    return image.scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
