"""Replay the synthetic rows of the original basic-viewing survey end to end."""
import csv
from pathlib import Path

import numpy as np
from PIL import Image
import pytest
from PySide6.QtCore import Qt

from basic_images import image, scan
from test_dicom_tags import qt_app
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.application.view_capabilities import view_capabilities
from voxplane.core.series_export import ExportRequest, export_series, export_sources
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker


def test_corrupt_rgb_cannot_be_exported_or_displayed_as_gray(tmp_path, qt_app):
    from pydicom import uid
    from voxplane.core.series_export import ExportError

    ds = image(uid.SecondaryCaptureImageStorage, "CT", np.zeros((40, 60), dtype="u1"))
    ds.PhotometricInterpretation = "RGB"
    series, = scan(tmp_path / "in", ds).series
    request = ExportRequest.from_sources(export_sources(series.instances), tmp_path / "output", "png", False)
    with pytest.raises(ExportError):
        export_series(request)
    policy = view_capabilities(series)
    assert policy.permits("tag") and not policy.permits("2d")
    assert not (tmp_path / "output").exists()


def survey():
    table = Path(__file__).resolve().parents[1] / "docs/validation/basic-viewing-baseline-20261218.csv"
    with table.open(encoding="utf8", newline="") as f:
        cases = [row for row in csv.DictReader(f) if row["来源"] == "合成样本"]
    assert len(cases) == 17
    return cases


@pytest.mark.parametrize("case", survey(), ids=lambda row: row["样本"])
def test_synthetic_survey_revisited(case, tmp_path, qt_app):
    count, rows, columns = (int(case[k]) for k in ("声明帧数", "行", "列"))
    assert case["Bits Stored"] == "8" and case["传输语法"] == "Explicit VR Little Endian"
    t, y, x = np.indices((count, rows, columns))
    expected = (2 * x + 3 * y + 63 * t).astype("u1")
    if case["光度解释"] == "RGB":
        expected = np.stack((expected, 255 - expected, (y + t).astype("u1")), axis=-1)
    ds = image(case["SOP Class UID"], case["Modality"], expected if count > 1 else expected[0],
               frames=count > 1)
    ds.PhotometricInterpretation = case["光度解释"]
    if count > 1:
        ds.FrameTime, ds.FrameIncrementPointer = 40, 0x00181063
    if case["样本"] in ("M02", "M03"):
        ds.PresentationIntentType = "FOR PROCESSING" if case["样本"] == "M03" else "FOR PRESENTATION"
    if case["光度解释"] == "MONOCHROME1":
        expected = 255 - expected
    snapshot = scan(tmp_path / "in", ds)
    series, = snapshot.series
    assert len(series.instances) == count
    policy = view_capabilities(series)
    if case["样本"] == "M03":
        assert policy.reason == "basic.processing" and not policy.permits("2d")
        assert policy.permits("tag")
        return
    if case["样本"] == "M04":
        # Intra-oral images remain on the generic fallback, outside 2.15–2.17.
        assert not policy.presentation_only
    else:
        assert policy.permits("2d") and not policy.permits("mpr")
        assert all(not i.ct_hu_pixels for i in series.instances)
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    worker = DicomRenderWorker(catalog, VolumeManager())
    output, errors = [], []
    worker.render_finished.connect(output.append, Qt.DirectConnection)
    worker.render_failed.connect(errors.append, Qt.DirectConnection)
    for n in ((0, 2, 1, 0) if count == 3 else (0,)):
        worker.handleRenderRequest(StackRenderRequest(request_id="survey", viewport_id="v",
                                                     series_uid=ds.SeriesInstanceUID, slice_index=n,
                                                     window=None, inverted=False))
        assert not errors
        result = output.pop()
        meta = result.frame_meta.instance_meta
        assert meta.sop_instance_uid == ds.SOPInstanceUID
        assert (meta.frame_index or 0) == n
        if case["样本"] == "M04":
            assert result.image.shape == (rows, columns)
            return
        np.testing.assert_array_equal(result.image, expected[n])
    request = ExportRequest.from_sources(export_sources(series.instances), tmp_path / "output", "png", False)
    files = sorted(export_series(request).directory.glob("*.png"))
    assert len(files) == count
    for n, path in enumerate(files):
        with Image.open(path) as raster:
            np.testing.assert_array_equal(np.asarray(raster), expected[n])
