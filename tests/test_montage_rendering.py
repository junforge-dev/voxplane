from __future__ import annotations

import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import (
    DicomFolderScanSnapshot,
    MontageRenderRequest,
    MontageRenderResult,
    WindowLevel,
)
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker


def _dataset() -> FileDataset:
    file_meta = FileMetaDataset()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(None, {}, file_meta=file_meta, preamble=b"\0" * 128)
    dataset.Rows = 2
    dataset.Columns = 2
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 1
    dataset.PixelData = np.array(
        [[-1000, 0], [40, 1000]],
        dtype=np.int16,
    ).tobytes()
    dataset.RescaleSlope = 1
    dataset.RescaleIntercept = 0
    dataset.WindowCenter = 40
    dataset.WindowWidth = 400
    dataset.StudyInstanceUID = "2.25.40"
    dataset.SeriesInstanceUID = "2.25.41"
    dataset.SOPInstanceUID = generate_uid()
    dataset.InstanceNumber = 1
    dataset.PixelSpacing = [1.0, 1.0]
    return dataset


def _catalog(tmp_path) -> SeriesCatalog:
    from voxplane.core.dicom_scanner import DicomFolderScanner
    catalog = SeriesCatalog()
    catalog.update(next(DicomFolderScanner().scan_files(
        [tmp_path / "slice.dcm"], folder=tmp_path, can_publish=lambda: False)))
    return catalog


def _request(request_id: str, window=None) -> MontageRenderRequest:
    return MontageRenderRequest(
        request_id=request_id,
        viewport_id="montage-1",
        series_uid="2.25.41",
        slice_index=0,
        window=window,
        inverted=False,
    )


def test_montage_worker_reuses_cached_modality_pixels_for_windowing(
    tmp_path,
    monkeypatch,
) -> None:
    from voxplane.core.dicom_loader import DicomLoader
    from pydicom.uid import CTImageStorage
    dataset = _dataset()
    dataset.SOPClassUID = CTImageStorage
    dataset.Modality = "CT"
    dataset.save_as(tmp_path / "slice.dcm", enforce_file_format=True)
    reads = []
    decode = DicomLoader.to_modality_pixels
    monkeypatch.setattr(DicomLoader, "to_modality_pixels", staticmethod(
        lambda source: reads.append(source.SOPInstanceUID) or decode(source)))
    worker = DicomRenderWorker(_catalog(tmp_path), VolumeManager())
    results = []
    worker.render_finished.connect(results.append)

    worker.handleRenderRequest(_request("request-1"))
    worker.handleRenderRequest(
        _request("request-2", WindowLevel(center=80.0, width=200.0))
    )

    assert len(reads) == 1
    assert all(isinstance(result, MontageRenderResult) for result in results)
    assert results[0].frame_meta.window == WindowLevel(40.0, 400.0)
    assert results[1].frame_meta.window == WindowLevel(80.0, 200.0)
    assert results[0].image_key == "montage-1:slice:0"
    assert worker._montage_cache.total_bytes == 16


def test_montage_reindex_uses_current_source_pixels_and_metadata(tmp_path):
    from dataclasses import replace
    from test_series_sidebar import phantom_series

    full_series = phantom_series(tmp_path, 1, "DEMO", "1.2.3.1", "20260903")
    first, second, third = full_series.instances
    catalog = SeriesCatalog()
    worker = DicomRenderWorker(catalog, VolumeManager())
    results = []
    worker.render_finished.connect(results.append)
    for number, instances in enumerate([(second, third), (first, second, third)]):
        catalog.update(DicomFolderScanSnapshot(tmp_path, len(instances), len(instances), 0,
                                              [replace(full_series, instances=instances)]))
        worker.handleRenderRequest(replace(_request(str(number)), series_uid=full_series.series_instance_uid))
    before, after = results
    assert before.frame_meta.instance_meta.sop_instance_uid == second.sop_instance_uid
    assert after.frame_meta.instance_meta.sop_instance_uid == first.sop_instance_uid
    assert after.frame_meta.geometry.image_position_patient == first.image_position_patient
    assert not np.array_equal(before.modality_pixel, after.modality_pixel)
