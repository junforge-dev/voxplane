"""Decode one frame of a representative instance into a small, detached QImage."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from voxplane.qt_export.export_images import frame_image


def read_series_thumbnail(path: Path, frame_index=None, *, scanned=False) -> QImage:
    import pydicom
    from voxplane.core.pixel_codecs import decode_pixels
    metadata = pydicom.dcmread(path, stop_before_pixels=True)
    from isotome_core.image_facts import check_presentation
    # Only the scan worker has already checked every plane of this revision.
    # A direct thumbnail request still needs the complete presentation check.
    facts = check_presentation(metadata, frame_index=frame_index if scanned else None)
    index = frame_index or 0
    pixels = decode_pixels(path, index=index, header=metadata)
    image = frame_image(pixels, metadata, index, thumbnail=frame_index is None)
    if facts and facts.pixel_aspect != 1:
        ratio = image.width() / image.height() / facts.pixel_aspect
        size = (128, max(1, round(128 / ratio))) if ratio >= 1 else (max(1, round(128 * ratio)), 128)
        return image.scaled(*size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return image.scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
