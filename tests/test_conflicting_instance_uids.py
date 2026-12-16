"""Keep distinct files with reused dataset UIDs and distinct file-meta UIDs."""
from pathlib import Path
import shutil

import pydicom
import pytest

from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.local_import import LocalImportStore
from voxplane.core.workspace_document import source_manifest, load_referenced_series
from voxplane.core.workspace_state import dumps, loads
from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker
from voxplane.ui.controller.tab.tag_controller import TagController
from voxplane.service.tag_read_service import TagReadService
from test_dicom_tags import qt_app, wait_until
from test_local_import import make_series


def conflicting_files(tmp_path):
    series = make_series(tmp_path, 3)
    paths = [i.path for i in series.instances]
    shared_uid = '1.2.826.0.1.3680043.10.999.9999'
    for index, path in enumerate(paths):
        ds = pydicom.dcmread(path)
        ds.ImagePositionPatient = [0, 0, float(index)]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        pixels = ds.pixel_array.copy()
        pixels[:] = index
        ds.PixelData = pixels.tobytes()
        source_uid = ds.file_meta.MediaStorageSOPInstanceUID
        ds.SOPInstanceUID = shared_uid
        # Preserve the inconsistent source header, as in the reported files.
        ds.save_as(path, enforce_file_format=False)
        header = pydicom.dcmread(path, stop_before_pixels=True)
        assert header.file_meta.MediaStorageSOPInstanceUID == source_uid
        assert header.SOPInstanceUID == shared_uid
    return paths, shared_uid


def scan(paths, root):
    return list(DicomFolderScanner().scan_files(paths, folder=root, can_publish=lambda: False))[-1]


def test_distinct_file_meta_uids_survive_and_exact_copies_are_skipped(tmp_path):
    paths, shared_uid = conflicting_files(tmp_path)
    before = {p: p.read_bytes() for p in paths}
    copy = tmp_path / 'copy.dcm'
    shutil.copy2(paths[0], copy)
    result = scan([*paths, copy], tmp_path)
    assert (result.total_file_count, result.dicom_file_count, result.skipped_file_count) == (4, 3, 1)
    assert len(result.series) == 1
    instances = result.series[0].instances
    assert len(instances) == len({i.frame_identity for i in instances}) == 3
    assert {i.sop_instance_uid for i in instances} == {shared_uid}
    assert len({i.media_storage_sop_instance_uid for i in instances}) == 3
    assert all(p.read_bytes() == before[p] for p in paths)


def test_incremental_merge_and_reimport_keep_all_colliding_instances(qt_app, tmp_path):
    paths, _ = conflicting_files(tmp_path)
    first, rest = scan(paths[:1], tmp_path), scan(paths[1:], tmp_path)
    store = LocalImportStore(tmp_path / 'cache')
    try:
        worker = DicomScanWorker(paths[1:], store, base_series={first.series[0].series_instance_uid: first.series[0]})
        merged = worker._merge_snapshot(rest)
        assert len(merged.series[0].instances) == 3
        worker = DicomScanWorker(paths, store, base_series={merged.series[0].series_instance_uid: merged.series[0]})
        repeated = worker._merge_snapshot(scan(paths, tmp_path))
        assert len(repeated.series[0].instances) == 3
    finally:
        store.cleanup()


def test_tag_pages_preserve_colliding_source_objects(qt_app, tmp_path):
    paths, shared_uid = conflicting_files(tmp_path)
    series = scan(paths, tmp_path).series[0]
    service = TagReadService()
    controller = TagController('uid-collision', series, service)
    try:
        assert controller.pageCount == 3
        controller.start()
        wait_until(lambda: not controller.loading)
        for page, instance in enumerate(series.instances, 1):
            controller.setPage(page)
            wait_until(lambda: not controller.loading)
            assert not controller.errorMessage
            assert controller.filePath == str(instance.path)
            assert controller.sopInstanceUid == shared_uid
    finally:
        controller.dispose()
        service.shutdown()


@pytest.mark.parametrize('legacy', [False, True])
def test_workspace_restores_every_colliding_source_without_modification(tmp_path, legacy):
    paths, _ = conflicting_files(tmp_path)
    before = {p: p.read_bytes() for p in paths}
    series = scan(paths, tmp_path).series[0]
    store = LocalImportStore(tmp_path / 'cache')
    target = tmp_path / 'review.voxworkspace'
    try:
        manifest = source_manifest(series, store, target)
        assert len(manifest['instances']) == len(manifest['sources']) == 3
        assert all('media_storage_sop_instance_uid' in sig for sig in manifest['instances'])
        if legacy:
            for signature in manifest['instances']:
                signature.pop('media_storage_sop_instance_uid')
                signature.pop('content_digest')
        document = loads(dumps({'series': [manifest]}))
        restored, missing = load_referenced_series(document, target, store)
        assert missing == []
        assert restored.dicom_file_count == 3
        assert [i.frame_identity for i in restored.series[0].instances] == [i.frame_identity for i in series.instances]
        assert all(p.read_bytes() == before[p] for p in paths)
    finally:
        store.cleanup()


def test_legacy_workspace_does_not_guess_between_ambiguous_sources(tmp_path):
    paths, _ = conflicting_files(tmp_path)
    for path in paths:
        dataset = pydicom.dcmread(path)
        dataset.ImagePositionPatient = [0, 0, 0]
        dataset.save_as(path, enforce_file_format=False)
    series = scan(paths, tmp_path).series[0]
    store = LocalImportStore(tmp_path / 'cache')
    target = tmp_path / 'old-review.voxworkspace'
    try:
        manifest = source_manifest(series, store, target)
        for signature in manifest['instances']:
            signature.pop('media_storage_sop_instance_uid')
            signature.pop('content_digest')
        restored, missing = load_referenced_series({'series': [manifest]}, target, store)
        assert missing == [series.series_instance_uid]
        assert restored.series == []
    finally:
        store.cleanup()


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_same_file_meta_uid_with_different_pixels_preserves_both_sources(tmp_path, split, reverse):
    from voxplane.core.series_import import merge_import_snapshot
    from voxplane.core.dicom_results import source_headers

    original = make_series(tmp_path, 1).instances[0].path
    alternative = tmp_path / 'other.dcm'
    ds = pydicom.dcmread(original)
    ds.PixelData = (ds.pixel_array + 100).tobytes()
    ds.save_as(alternative, enforce_file_format=True)
    paths = [original, alternative]
    if reverse:
        paths.reverse()
    if split:
        previous, incoming = (scan([p], tmp_path) for p in paths)
        result = merge_import_snapshot(incoming, {s.series_instance_uid: s for s in previous.series})
        assert result.existing_file_count == 0
    else:
        result = scan(paths, tmp_path)
        assert result.duplicate_file_count == 0
    series, = result.series
    assert {i.path for i in series.instances} == {original, alternative}
    assert len({i.frame_identity for i in series.instances}) == 2
    with pytest.raises(ValueError):
        source_headers(series.instances, {})

    store = LocalImportStore(tmp_path / 'cache')
    try:
        target = tmp_path / 'review.voxworkspace'
        manifest = source_manifest(series, store, target)
        restored, missing = load_referenced_series({'series': [manifest]}, target, store)
        assert missing == []
        assert len(restored.series[0].instances) == 2
    finally:
        store.cleanup()


def test_legacy_missing_file_meta_never_selects_one_of_two_valid_geometry_matches(tmp_path):
    paths, uid = conflicting_files(tmp_path)
    for path in paths:
        ds = pydicom.dcmread(path)
        ds.ImagePositionPatient = [0, 0, 0]
        if path == paths[0]:
            ds.file_meta.MediaStorageSOPInstanceUID = uid
        ds.save_as(path, enforce_file_format=False)
    series = scan(paths, tmp_path).series[0]
    store = LocalImportStore(tmp_path / 'cache')
    try:
        target = tmp_path / 'review.voxworkspace'
        manifest = source_manifest(series, store, target)
        manifest['instances'] = [next(sig for sig in manifest['instances']
                                      if 'media_storage_sop_instance_uid' not in sig)]
        manifest['instances'][0].pop('content_digest')  # pre-digest manifest
        restored, missing = load_referenced_series({'series': [manifest]}, target, store)
        assert missing == [series.series_instance_uid]
        assert restored.series == []
    finally:
        store.cleanup()


def test_reimport_moved_file_recovers_missing_catalog_path(tmp_path):
    from voxplane.core.series_import import merge_import_snapshot

    original = make_series(tmp_path, 1).instances[0].path
    old = scan([original], tmp_path).series[0]
    moved = original.rename(tmp_path / "moved.dcm")
    incoming = scan([moved], tmp_path)
    merged = merge_import_snapshot(incoming, {old.series_instance_uid: old})
    series, = merged.series
    assert [i.path for i in series.instances] == [moved]


def test_moved_file_with_known_collision_digest_relinks_only_its_own_frames(tmp_path):
    from voxplane.core.series_import import merge_import_snapshot

    original = make_series(tmp_path, 1).instances[0].path
    different = tmp_path / 'different.dcm'
    ds = pydicom.dcmread(original)
    ds.PixelData = (ds.pixel_array + 20).tobytes()
    ds.save_as(different, enforce_file_format=True)
    previous = scan([original, different], tmp_path).series[0]
    old_digests = {frame.content_digest for frame in previous.instances}
    moved = original.rename(tmp_path / 'relinked.dcm')
    merged = merge_import_snapshot(scan([moved], tmp_path), {previous.series_instance_uid: previous})
    series, = merged.series
    assert {i.path for i in series.instances} == {moved, different}
    assert {i.content_digest for i in series.instances} == old_digests
    assert merged.existing_file_count == 1
