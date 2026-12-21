"""Opt-in review of the unmodified XA-MONO2-8-12x-catheter.dcm from GDCMData."""
import os
from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QUrl
from PIL import Image

from test_dicom_tags import qt_app, wait_until
from test_multiframe_review import center, committed, select
from test_pacs_qml import scene
from test_tag_qml import click, find
from voxplane.core.series_export import ExportRequest, export_series, export_sources


SAMPLE = os.environ.get("VOXPLANE_XA_SAMPLE")
SOURCE_DIGEST = "abba54b308ef8f606285b744572ab708b125f33acf726b58530879e0dc4edf42"
# Decoded byte planes, frame major, in native row order. GDCM and DCMTK agree.
PIXEL_DIGEST = "84cbb5da26f0e803caae62a2dbe9b6023d8f1873609b12f326c1bd262c544813"


@pytest.mark.skipif(not SAMPLE, reason="Set VOXPLANE_XA_SAMPLE to the public GDCMData file")
def test_lossless_xa_source_pixels_controls_playback_and_export(scene, tmp_path):
    source = Path(SAMPLE).resolve()
    assert sha256(source.read_bytes()).hexdigest() == SOURCE_DIGEST
    window, app, warnings = scene
    panel, workspace = app.panelController, app.workspaceController
    assert panel.importUrls([QUrl.fromLocalFile(str(source))])
    wait_until(lambda: not panel.scanning)
    assert panel.activeSeriesUid and not panel.importError, panel.statusMessage
    series = app._series_catalog.get_series(panel.activeSeriesUid)
    assert [i.frame_index for i in series.instances] == list(range(12))
    assert not panel.canOpenSeriesView(panel.activeSeriesUid, "mpr")
    panel.openSeriesView(panel.activeSeriesUid, "2d")
    wait_until(lambda: workspace.activeViewport is not None and committed(workspace.activeViewport, 0))
    view, tab = workspace.activeViewport, workspace.activeTab
    tab.toolController.activateTool("play")
    wait_until(lambda: find(window, "cineTiming").isVisible())
    planes = np.empty((12, 512, 512), dtype=np.uint8)
    for index in (11, 0, 9, 3, 2, 6, 4, 10, 1, 7, 5, 8):
        select(view, index)
        assert view._frame_meta.instance_meta.frame_index == index
        assert view.overlayInfo["sourceFrameNumber"] == index + 1
        info = tab.cine.info
        assert info["timed"] and (info["frame"], info["timeMs"]) == (index + 1, index * 33)
        assert f"Frame: {index + 1} / 12" in find(window, "overlay-topLeft").property("text")
        planes[index] = view._modality_pixel
        np.testing.assert_array_equal(view._modality_pixel, planes[index])
        # A display pixel can straddle adjacent source pixels at fit-to-window zoom.
        patch = planes[index, 255:258, 255:258]
        low, high = int(patch.min()) - 1, int(patch.max()) + 1
        wait_until(lambda: all(low <= c <= high for c in center(window, view)))
    assert sha256(planes.tobytes()).hexdigest() == PIXEL_DIGEST
    select(view, 0)
    shown = []
    view.imageSourceChanged.connect(lambda: shown.append(view.sliceIndex))
    click(window, find(window, "phasePlaybackButton"))
    wait_until(lambda: not tab.playing and committed(view, 11), timeout=10000)
    assert shown == list(range(1, 12))
    assert "FPS" in find(window, "cineActualRate").property("text")
    out = export_series(ExportRequest.from_sources(export_sources([series.instances[11]]),
                                                  tmp_path / "export", "png", False))
    file, = out.directory.iterdir()
    with Image.open(file) as image:
        np.testing.assert_array_equal(np.asarray(image.convert("L")), planes[11])
    assert not warnings, warnings
