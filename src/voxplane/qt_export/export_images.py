"""Full-resolution PNG rendering without viewport annotations or thumbnails."""
from voxplane.i18n import message as _msg

import numpy as np
from PySide6.QtGui import QImage

from voxplane.core.dicom_loader import DicomLoader, source_voi, source_voi_lut
from voxplane.model import WindowLevel


def full_range_review_image(pixels, *, inverted):
    """Expose the finite stored values in one grayscale frame for DICOM review."""
    finite = np.isfinite(pixels)
    gray = np.zeros(pixels.shape, dtype=np.uint8)
    values = pixels[finite]
    if values.size:
        low, high = float(values.min()), float(values.max())
        if high > low:
            # Split an extreme cross-zero range before subtracting its endpoints.
            values = values.astype(np.float64, copy=False)
            if high - low == float("inf"):
                values, low, high = values * .5, low * .5, high * .5
            gray[finite] = np.rint((values - low) / (high - low) * 255)
        if inverted:
            gray[finite] = 255 - gray[finite]
    height, width = gray.shape
    return QImage(gray.data, width, height, gray.strides[0], QImage.Format_Grayscale8).copy()


def frame_image(pixels, dataset, frame_index=0, *, thumbnail=False, ct_per_frame_range=False):
    """Render a decoded frame using its DICOM window and modality transform."""
    from isotome_core.image_facts import check_presentation, presentation_header
    presentation = check_presentation(dataset, frame_index=frame_index)
    dataset = presentation_header(dataset)
    # Enhanced objects can override the shared transform/window per frame.
    from pydicom.dataset import Dataset
    metadata = Dataset()
    metadata.update(dataset)
    if presentation and presentation.frame_count > 1:
        metadata._voxplane_frame_index = frame_index
    if hasattr(dataset, "file_meta"):
        metadata.file_meta = dataset.file_meta
    else:
        metadata.set_original_encoding(*dataset.original_encoding)
    for sequence, index in (("SharedFunctionalGroupsSequence", 0),
                            ("PerFrameFunctionalGroupsSequence", frame_index)):
        groups = getattr(dataset, sequence, [])
        if index < len(groups):
            for keyword in ("PixelValueTransformationSequence", "FrameVOILUTSequence"):
                items = getattr(groups[index], keyword, [])
                if items:
                    metadata.update(items[0])
    from voxplane.core.enhanced_frames import is_enhanced_image, frame_metadata
    if is_enhanced_image(dataset):
        metadata = frame_metadata(dataset, frame_index)
    from voxplane.core.color_image import is_color
    photometric = str(getattr(metadata, "PhotometricInterpretation", ""))
    if is_color(metadata):
        from voxplane.qt_export.color_profile import display_rgb
        rgb = display_rgb(pixels, metadata)
        fmt = QImage.Format_RGB888 if rgb.shape[2] == 3 else QImage.Format_RGBA8888
        return QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], fmt).copy()
    modality = str(getattr(dataset, "Modality", "")).upper()
    # Use the viewer's source VOI and fallback. Per-slice extrema would give
    # identical HU different brightness on consecutive CT images without VOI.
    scalar_mr = modality == "MR" and (is_enhanced_image(dataset) or (
        str(getattr(dataset, "SOPClassUID", "")) == "1.2.840.10008.5.1.4.1.1.4"
        and int(getattr(dataset, "NumberOfFrames", 1)) == 1))
    use_ct_window = modality == "CT"
    if use_ct_window and ct_per_frame_range and not is_enhanced_image(dataset):
        from pydicom.uid import CTImageStorage
        from voxplane.core.ct import classic_ct_value_meta, has_voi_declaration
        # Recheck each frame, including mixed series with their own windows.
        if (getattr(dataset, "SOPClassUID", None) == CTImageStorage
                and not has_voi_declaration(metadata) and classic_ct_value_meta(metadata).unit == "HU"):
            use_ct_window = False
    if presentation or (pixels.ndim == 2 and (use_ct_window or scalar_mr)):
        result = DicomLoader().load_dataset(metadata, None, False,
                    modality_pixels=DicomLoader.rescale_pixels(pixels, metadata))
        pixels = result.image
        image_format = QImage.Format_RGB888 if pixels.ndim == 3 else QImage.Format_Grayscale8
    elif pixels.ndim == 2:
        values = DicomLoader.rescale_pixels(pixels, metadata)
        valid = np.isfinite(values)
        window, function = source_voi(metadata)
        lut = source_voi_lut(metadata)
        if lut is not None:
            pixels = lut.apply(values, photometric == "MONOCHROME1")
        else:
            if window is None:
                finite = values[valid]
                if not finite.size:
                    low, high = 0., 1.
                elif thumbnail:
                    low, high = np.percentile(finite, [1, 99])
                else:
                    low, high = float(finite.min()), float(finite.max())
                window = WindowLevel((low + high) / 2, max(1, high - low))
            pixels = DicomLoader.apply_window(
                values, window, photometric == "MONOCHROME1",
                minimum_width=min(1.0, window.width), voi_lut_function=function,
            )
        image_format = QImage.Format_Grayscale8
    elif pixels.ndim == 3 and pixels.shape[2] in (3, 4):
        if pixels.dtype != np.uint8:
            maximum = (np.iinfo(pixels.dtype).max if photometric == "PALETTE COLOR"
                       else 2 ** int(getattr(metadata, "BitsStored", 8)) - 1)
            pixels = np.clip(pixels.astype(float) * 255 / max(1, maximum), 0, 255).astype(np.uint8)
        image_format = QImage.Format_RGB888 if pixels.shape[2] == 3 else QImage.Format_RGBA8888
    else:
        raise ValueError(_msg('text.0256'))
    pixels = np.ascontiguousarray(pixels)
    height, width = pixels.shape[:2]
    return QImage(pixels.data, width, height, pixels.strides[0], image_format).copy()
