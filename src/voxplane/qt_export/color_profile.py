"""Convert decoded DICOM color samples once, before display or PNG rendering."""

import numpy as np
from PySide6.QtGui import QColorSpace, QImage

_NAMED = {
    "SRGB": QColorSpace.SRgb,
    "ADOBERGB": QColorSpace.AdobeRgb,
    "ROMMRGB": QColorSpace.ProPhotoRgb,
    "DISPLAYP3": QColorSpace.DisplayP3,
}


def _source_space(header):
    label = str(getattr(header, "ColorSpace", "") or "").strip().upper()
    profile = getattr(header, "ICCProfile", None)
    if not profile and label in ("", "SRGB"):
        return None
    from isotome_core.pixel_codecs import PixelDecodeError
    if label and label not in _NAMED:
        raise PixelDecodeError("viewer.colorProfileUnsupported")
    declared = QColorSpace(_NAMED[label]) if label else None
    if not profile:
        return declared
    # DICOM PS3.3 C.11.15 specifies an RGB input profile, even for
    # images decoded from YBR. Avoid guessing when the two tags disagree.
    if (not isinstance(profile, bytes) or len(profile) < 132
            or int.from_bytes(profile[:4], "big") != len(profile)
            or profile[12:20] != b"scnrRGB " or profile[20:24] not in (b"XYZ ", b"Lab ")
            or profile[36:40] != b"acsp"):
        raise PixelDecodeError("viewer.colorProfileUnsupported")
    space = QColorSpace.fromIccProfile(profile)
    if (not space.isValid() or space.colorModel() != QColorSpace.ColorModel.Rgb
            or (declared is not None and declared != space)):
        raise PixelDecodeError("viewer.colorProfileUnsupported")
    return None if space == QColorSpace(QColorSpace.SRgb) else space


def display_rgb(pixels, header):
    """Return an owned sRGB raster with no attached source description."""
    # The render worker also exists in an empty workspace. Delay the
    # pydicom imports until the first decoded color frame.
    from isotome_core.color_image import color_pixels
    source = _source_space(header)
    if source is None:
        return color_pixels(pixels, header)
    target = QColorSpace(QColorSpace.SRgb)
    # Preserve low values through the transfer curve. Limit temporary
    # high-depth buffers to strips even for large single-frame photographs.
    high = header.BitsStored > 8 or header.PhotometricInterpretation == "PALETTE COLOR"
    height, width = pixels.shape[:2]
    step = max(1, 1_048_576 // width)
    result = None
    for y in range(0, height, step):
        rgb = color_pixels(pixels[y:y + step], header, output_bits=16 if high else 8)
        rows, _, channels = rgb.shape
        if result is None:
            result = np.empty((height, width, channels), np.uint8)
        if high:
            fmt = QImage.Format_RGBA64
            if channels == 3:
                rgba = np.empty((rows, width, 4), np.uint16)
                rgba[:, :, :3] = rgb
                rgba[:, :, 3] = 65535
                rgb = rgba
        else:
            fmt = QImage.Format_RGB888 if channels == 3 else QImage.Format_RGBA8888
        image = QImage(rgb.data, width, rows, rgb.strides[0], fmt)
        image.setColorSpace(source)
        converted = image.convertedToColorSpace(target, QImage.Format_RGBA8888)
        if converted.isNull():
            from isotome_core.pixel_codecs import PixelDecodeError
            raise PixelDecodeError("viewer.colorProfileUnsupported")
        values = np.frombuffer(converted.constBits(), np.uint8).reshape(rows, width, 4)
        result[y:y + rows] = values[:, :, :channels]
    return result
