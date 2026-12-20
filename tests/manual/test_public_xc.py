"""Opt-in review of unmodified VL Photographic objects from ISIC 2020 (corrected)."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path

import numpy as np
from PIL import Image
import pydicom
from pydicom.encaps import get_frame
import pytest
from PySide6.QtCore import QSize, QUrl, Qt
from PySide6.QtGui import QImage

from test_dicom_tags import qt_app, wait_until
from test_multiframe_review import center, committed
from test_pacs_qml import scene
from voxplane.core.series_export import ExportRequest, export_series, export_sources


SOURCE = os.environ.get("VOXPLANE_XC_SAMPLE_DIR")
FILES = {
    "ISIC_0520611.dcm": "c6f2173a496f520378a3bcc92722a155b76c81b089a67f5fb826e487d61f4cfa",
    "ISIC_1182408.dcm": "fb55dc748689e0cb5b7ac5f5b05d223b9da48aea8080f695bb4345491452c4db",
    "ISIC_4502147.dcm": "34d443eaeea5c02d4c3efa016a0928b78cee7420e35d40bd76367223c7bf6749",
    "ISIC_4732028.dcm": "cfd9415b5a82cda751284900c4ccbde010febacced78995799db2f405255cd41",
    "ISIC_4876529.dcm": "a4e83fb70646d8fe80839dcfd23e1e21170174ad8133e1c85504fe06725a8888",
    "ISIC_8128698.dcm": "2fd34416e862c222ea2ca6fc1b89d9fa02d0a1b39610a53bbc69f0af513b0d3f",
    "ISIC_9114248.dcm": "a390f386001484e774801b2f3a7084a43c518dcb64871700ecb49e80632fe68e",
    "ISIC_9509950.dcm": "76a476ecc01451ce9a53f9411b7e34921c3bff77161872c3af443cfe324ed977",
}


def _image(app, url):
    assert url.startswith("image://dicom/")
    result = app._image_provider.requestImage(url.removeprefix("image://dicom/"), QSize(), QSize())
    assert not result.isNull()
    return result.convertToFormat(QImage.Format_RGB888)


@pytest.mark.skipif(not SOURCE, reason="Set VOXPLANE_XC_SAMPLE_DIR to the corrected ISIC 2020 test files")
@pytest.mark.parametrize("name", FILES)
def test_xc_photograph_thumbnail_view_and_png(scene, tmp_path, name):
    source = Path(SOURCE).resolve() / name
    assert sha256(source.read_bytes()).hexdigest() == FILES[name]
    ds = pydicom.dcmread(source)
    assert ds.SOPClassUID == pydicom.uid.VLPhotographicImageStorage
    assert ds.file_meta.TransferSyntaxUID == pydicom.uid.JPEGBaseline8Bit
    assert ds.PhotometricInterpretation == "YBR_FULL_422"
    # Compare the same embedded JPEG, never the pre-compression photograph.
    with Image.open(BytesIO(get_frame(ds.PixelData, 0, number_of_frames=1))) as jpeg:
        rgb = np.asarray(jpeg.convert("RGB"))
    verify_photo(scene, tmp_path, source, ds, rgb, "XC")


def verify_photo(scene, tmp_path, source, ds, rgb, kind):
    rows, cols = ds.Rows, ds.Columns
    assert rgb.shape == (rows, cols, 3)
    window, app, warnings = scene
    panel, workspace = app.panelController, app.workspaceController
    assert panel.importUrls([QUrl.fromLocalFile(str(source))])
    wait_until(lambda: not panel.scanning, timeout=15000)
    uid = panel.activeSeriesUid
    assert uid == ds.SeriesInstanceUID and not panel.importError
    assert not panel.canOpenSeriesView(uid, "mpr")
    panel.openSeriesView(uid, "2d")
    wait_until(lambda: workspace.activeViewport is not None and committed(workspace.activeViewport, 0),
               timeout=15000)
    view = workspace.activeViewport
    assert view.overlayInfo["presentationKind"] == kind
    assert not view.supportsCtWindow and view._modality_pixel is None
    assert view._frame_meta.instance_meta.sop_instance_uid == ds.SOPInstanceUID
    shown = _image(app, view.imageSource)
    assert shown.size() == QSize(cols, rows)
    raster = np.frombuffer(shown.constBits(), dtype=np.uint8).reshape(rows, shown.bytesPerLine())
    assert np.array_equal(raster[:, :cols * 3].reshape(rgb.shape), rgb)
    # The fitted viewport samples multiple full-resolution pixels at its centre.
    cx, cy = cols // 2, rows // 2
    patch = rgb[cy - 12:cy + 13, cx - 12:cx + 13].astype(int)
    low, high = patch.min(axis=(0, 1)) - 1, patch.max(axis=(0, 1)) + 1
    wait_until(lambda: all(lo <= c <= hi for lo, c, hi in zip(low, center(window, view), high)))
    wait_until(lambda: uid in panel._thumbnails, timeout=15000)
    thumbnail = _image(app, panel._thumbnails[uid])
    expected = shown.scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    assert thumbnail == expected
    series = app._series_catalog.get_series(uid)
    result = export_series(ExportRequest.from_sources(export_sources(series.instances),
                                                     tmp_path / "export", "png", False))
    output, = result.directory.glob("*.png")
    with Image.open(output) as png:
        assert np.array_equal(np.asarray(png.convert("RGB")), rgb)
    assert not warnings, warnings
