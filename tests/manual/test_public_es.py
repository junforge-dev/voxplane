"""HyperKvasir photographs in synthetic ES wrappers, not vendor DICOM.

Borgli et al. (2020), https://doi.org/10.1038/s41597-020-00622-y
"""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path

import numpy as np
from PIL import Image
import pydicom
from pydicom.encaps import encapsulate
import pytest

from basic_images import image
from test_dicom_tags import qt_app
from test_pacs_qml import scene
from manual.test_public_xc import verify_photo


SOURCE = os.environ.get("VOXPLANE_ES_JPEG_DIR")
FILES = {
    "16cef1f6-a672-44b6-b844-b27536783283.jpg": "d314c5a5d14e641e6b102c7efa8c237e1b6ec3ad7c50522aeb1cca6103087e25",
    "15b6ef17-6284-4d49-8234-c8c69607deb5.jpg": "cf6fd97aae617938f115d8db88f5b619346931c29a1cd9b91e3c1fa1301a2973",
    "17a94228-d3ee-4d9f-93ca-e2f2e9f1eaab.jpg": "b3e891908098ca9341cde42203ed5bd10ba6f8b2b7170a4384ddb6fd81ce3e4a",
    "18f9a5a9-3a60-40d5-b215-c1f557642a8b.jpg": "9afd00f438e8081adc7a5b7bb4a48d0336094d61ab255e9eb0769ed31a6c52cc",
    "19cb7941-041d-41f0-96d1-10309cb4620d.jpg": "41ff6b2b654673bc2307e8f69b2adb78d8d4453024be1fcb57d6932a0bc9cf0a",
    "019dde5f-446b-487f-b5bd-84f2072434bc.jpg": "7ef95fdd368c5790d628565db302972dc41b9306010627176047cf45bab1e248",
    "19fe1d32-3503-4872-8852-090310b2c06f.jpg": "6d2aa46f19a763cbe7d4ff7ee203ab1a1dfb8e38738f101fdef33fb120c4740b",
    "20a1a12b-7813-43aa-96c6-39123641c4aa.jpg": "cccd7ec8ecaa0bb7bb7c4833308d7a3bc99ef79a534194d0ca2bdae080f20241",
}


@pytest.mark.skipif(not SOURCE, reason="Set VOXPLANE_ES_JPEG_DIR to the HyperKvasir bbps-2-3 directory")
@pytest.mark.parametrize("name", FILES)
def test_endoscopy_jpeg_thumbnail_view_and_png(scene, tmp_path, name):
    jpeg = (Path(SOURCE) / name).read_bytes()
    assert sha256(jpeg).hexdigest() == FILES[name]
    with Image.open(BytesIO(jpeg)) as photo:
        reference = np.asarray(photo.convert("RGB"))
    ds = image(pydicom.uid.VLEndoscopicImageStorage, "ES", reference)
    ds.file_meta.TransferSyntaxUID = pydicom.uid.JPEGBaseline8Bit
    ds.PhotometricInterpretation = "YBR_FULL_422"
    ds.LossyImageCompression = "01"
    ds.PixelData = encapsulate([jpeg])
    source = tmp_path / "endoscopy.dcm"
    ds.save_as(source, enforce_file_format=True)

    # Verify the conversion independently of the production RGB converter.
    # Pillow and DCMTK agree. Two individual green values round differently
    # at the half-unit boundary. Keep both coordinates explicit.
    ybr = pydicom.pixels.pixel_array(source, decoding_plugin="gdcm", raw=True)
    y, cb, cr = ybr.astype(np.float64).transpose(2, 0, 1)
    cb -= 128
    cr -= 128
    colors = np.stack((y + 1.402 * cr, y - .344136 * cb - .714136 * cr, y + 1.772 * cb), axis=-1)
    expected = np.clip(np.floor(colors + .5), 0, 255).astype(np.uint8)
    boundary = {
        "15b6ef17-6284-4d49-8234-c8c69607deb5.jpg": [[446, 604, 1]],
        "20a1a12b-7813-43aa-96c6-39123641c4aa.jpg": [[438, 603, 1]],
    }.get(name, [])
    assert np.argwhere(expected != reference).tolist() == boundary
    for y, x, ch in boundary:
        assert abs(int(expected[y, x, ch]) - int(reference[y, x, ch])) == 1
        assert abs(colors[y, x, ch] % 1 - .5) < .0001
    verify_photo(scene, tmp_path, source, ds, expected, "ES")
