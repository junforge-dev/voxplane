"""Match source, archive and loopback DICOMweb bytes across all three milestones."""
from io import BytesIO
from threading import Event
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pydicom
from pydicom import uid
import pytest

from basic_images import image
import test_pacs
from test_dimse import client as dimse_client, peer
from test_dicom_tags import qt_app
from test_multiframe_review import clip
from test_pacs import STUDY, SERIES, pacs_server, profile
from test_projection_cine import projection
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.local_import import LocalImportStore, ImportCancelled
from voxplane.core.workspace_document import FORMAT, VERSION, load_referenced_series, source_manifest
from voxplane.pacs.client import Cancelled, DicomWebClient
from voxplane.pacs.importer import import_series


def cases(stage):
    if stage == "215":
        good = image(data=np.arange(4096, dtype="<u2").reshape(64, 64))
        good.WindowCenter, good.WindowWidth = 2048, 4096
        limited = image(uid.DigitalXRayImageStorageForProcessing)
        bad = image()
    elif stage == "216":
        good, limited, bad = clip(), clip(), clip()
        limited.NumberOfFrames = 0
    else:
        good, limited, bad = projection(mask=True), projection(), projection()
        limited.SOPClassUID = limited.file_meta.MediaStorageSOPClassUID = uid.EnhancedXAImageStorage
    bad.PixelData = bytes(2)
    sources = {}
    for n, ds in enumerate((good, limited, bad), 1):
        ds.StudyInstanceUID, ds.SeriesInstanceUID = STUDY, SERIES
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = SERIES + "." + str(n)
        ds.InstanceNumber = n
        stream = BytesIO()
        ds.save_as(stream, enforce_file_format=True)
        sources[n] = stream.getvalue()
    return sources


def check_snapshot(snapshot, stage, original):
    series, = snapshot.series
    loader = DicomLoader()
    frame_count = 1 if stage == "215" else 3
    frames = series.instances
    assert len(frames) == 2 * frame_count + 1
    assert len({frame.path for frame in frames}) == 3
    assert len({frame.frame_identity for frame in frames}) == len(frames)
    for n, instance in enumerate(frames[:frame_count]):
        assert instance.transfer_syntax == uid.ExplicitVRLittleEndian.name
        assert pydicom.dcmread(instance.path, stop_before_pixels=True).file_meta.TransferSyntaxUID == uid.ExplicitVRLittleEndian
        assert instance.path.read_bytes() == original[1]
        assert instance.frame_index == (None if stage == "215" else n)
        _, values = loader.read_frame(instance.path, instance.frame_index, expected_instance=instance)
        if stage == "215":
            np.testing.assert_array_equal(values, np.arange(4096).reshape(64, 64))
        else:
            expected = (0, 55, 110) if stage == "216" else (40, 115, 175)
            np.testing.assert_array_equal(values, expected[n])
        assert instance.image_facts.has_mask_operation == (stage == "217")
    limited, bad = frames[frame_count:frame_count+2]
    assert limited.image_facts.reason == {
        "215": "basic.processing", "216": "viewer.frameLayoutUnsupported", "217": "basic.enhancedProjection"
    }[stage]
    for n, item in [(2, limited), (3, bad)]:
        assert item.path.read_bytes() == original[n]
        assert pydicom.dcmread(item.path, stop_before_pixels=True).file_meta.TransferSyntaxUID == uid.ExplicitVRLittleEndian
        with pytest.raises(ValueError):
            loader.read_frame(item.path, item.frame_index, expected_instance=item)
    first = frames[0]
    _, pixels = loader.read_frame(first.path, first.frame_index, expected_instance=first)
    assert pixels.shape == (first.rows, first.columns)
    return tuple(i.frame_identity for i in frames)


@pytest.mark.parametrize("stage", ["215", "216", "217"])
def test_folder_zip_cancel_retry_relocate_and_reopen(qt_app, tmp_path, stage):
    sources = cases(stage)
    folder = tmp_path / "folder"
    folder.mkdir()
    archive = tmp_path / "all.zip"
    with ZipFile(archive, "w", ZIP_DEFLATED) as z:
        for n, data in sources.items():
            path = folder / f"image{n}.dcm"
            path.write_bytes(data)
            z.write(path, "same/" + path.name)
    scanner = DicomFolderScanner()
    local = list(scanner.scan(folder))[-1]
    truth = check_snapshot(local, stage, sources)
    # Exercise the application's temporary store. Explicit roots belong to the caller.
    store = LocalImportStore()
    first_cache = store.root
    saved = tmp_path / "test.voxworkspace"
    try:
        event = Event()
        with pytest.raises(ImportCancelled):
            store.prepare([archive], cancelled=event.is_set, progress=lambda _: event.set())
        assert not list(first_cache.rglob("*.dcm"))
        extracted = store.prepare([archive])
        packed = list(scanner.scan_files(extracted, folder=tmp_path))[-1]
        assert check_snapshot(packed, stage, sources) == truth
        both = list(scanner.scan_files([*extracted, *folder.iterdir()], folder=tmp_path))[-1]
        assert both.duplicate_file_count == 3
        assert check_snapshot(both, stage, sources) == truth
        doc = dict(format=FORMAT, version=VERSION, tabs=[],
                   series=[source_manifest(s, store, saved) for s in packed.series])
    finally:
        store.cleanup()
    assert not first_cache.exists() and all(not p.exists() for p in extracted)
    new_path = archive.rename(tmp_path / "relocated.zip")
    fresh = LocalImportStore()
    second_cache = fresh.root
    try:
        _, missing = load_referenced_series(doc, saved, fresh)
        assert missing
        snapshot, missing = load_referenced_series(doc, saved, fresh, extra_paths=[new_path])
        assert not missing
        assert check_snapshot(snapshot, stage, sources) == truth
    finally:
        fresh.cleanup()
    assert not second_cache.exists() and new_path.exists()


@pytest.mark.parametrize("order", [(0, 0, 2), (0, 1), (1, 0, 2)])
def test_workspace_cannot_drop_repeat_or_scramble_an_ordinary_clip(tmp_path, order):
    folder = tmp_path / "input"
    folder.mkdir()
    clip().save_as(folder / "clip.dcm", enforce_file_format=True)
    series, = list(DicomFolderScanner().scan(folder))[-1].series
    store = LocalImportStore(tmp_path / "cache")
    try:
        doc = tmp_path / "incomplete.voxworkspace"
        manifest = source_manifest(series, store, doc)
        manifest["instances"] = [manifest["instances"][i] for i in order]
        with pytest.raises(ValueError):
            load_referenced_series({"series": [manifest]}, doc, store)
    finally:
        store.cleanup()


@pytest.mark.parametrize("stage", ["215", "216", "217"])
def test_qido_wado_bytes_cancel_and_retry(qt_app, tmp_path, stage, pacs_server, monkeypatch):
    sources = cases(stage)
    monkeypatch.setattr(test_pacs, "dicom_bytes", sources.__getitem__)
    modality = {"215": "DX", "216": "US", "217": "XA"}[stage]
    pacs_server.series_rows[0]["00080060"] = test_pacs.element("CS", modality)
    cancel = Event()
    client = DicomWebClient(profile(pacs_server), cancel)
    query = client.series(STUDY, 0, 20)
    with pytest.raises(Cancelled):
        import_series(client, query, tmp_path, lambda n, _: cancel.set() if n else None)
    assert not list(tmp_path.glob("import-*"))
    cancel.clear()
    result = import_series(client, query, tmp_path, lambda *_: None)
    try:
        truth = check_snapshot(result.snapshot, stage, sources)
        repeat = import_series(client, query, tmp_path, lambda *_: None,
                               base_series={SERIES: result.snapshot.series[0]})
        try:
            assert check_snapshot(repeat.snapshot, stage, sources) == truth
        finally:
            repeat.discard()
        requests = [headers for path, headers in pacs_server.requests if "/instances/" in path]
        assert len(requests) >= 7
        assert all("transfer-syntax=" + str(uid.ExplicitVRLittleEndian) in h["Accept"] for h in requests)
    finally:
        result.discard()
    assert not list(tmp_path.glob("import-*"))


@pytest.mark.parametrize("stage", ["215", "216", "217"])
def test_dimse_store_preserves_identity_syntax_and_pixels(qt_app, tmp_path, stage, peer):
    files = cases(stage)
    peer.datasets = [pydicom.dcmread(BytesIO(data)) for data in files.values()]
    for sop in {ds.SOPClassUID for ds in peer.datasets}:
        peer.ae.add_requested_context(sop, uid.ExplicitVRLittleEndian)
    client = dimse_client(peer)
    result = import_series(client, client.series(STUDY, 0, 20), tmp_path, lambda *_: None)
    try:
        # C-STORE constructs its own Part 10 file meta. Compare the complete
        # received dataset, then check the actual file consumed by the viewer.
        received = {}
        for path in result.folder.glob("*.dcm"):
            ds = pydicom.dcmread(path)
            n = int(ds.InstanceNumber)
            assert ds.file_meta.TransferSyntaxUID == uid.ExplicitVRLittleEndian
            assert ds == peer.datasets[n - 1]
            assert ds.PixelData == peer.datasets[n - 1].PixelData
            received[n] = path.read_bytes()
        assert set(received) == set(files)
        check_snapshot(result.snapshot, stage, received)
    finally:
        result.discard()
    assert not result.folder.exists()
