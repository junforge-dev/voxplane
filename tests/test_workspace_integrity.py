"""File-backed regression cases for source swaps and parallel sessions."""
from hashlib import sha256
from pathlib import Path
import os
from threading import Event

import pydicom
import pytest
from PySide6.QtCore import QLockFile

from voxplane.core.local_import import LocalImportStore
from voxplane.core.workspace_document import load_referenced_series, source_manifest, read_document
from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from test_dicom_tags import qt_app, wait_until
from test_source_integrity import scanned_ct
from test_workspace_persistence import draw_length, populated_app


def replace_value(path, field):
    old = path.stat()
    ds = pydicom.dcmread(path)
    if field == 'pixels':
        data = ds.pixel_array.copy()
        data[0, 0] += 1
        ds.PixelData = data.tobytes()
    elif field == 'study':
        ds.StudyInstanceUID = "1.2.3.8"
    elif field == 'patient':
        ds.PatientID = "B"
    elif field == 'frame':
        ds.FrameOfReferenceUID = "2.25.10"
    else:
        ds.RescaleSlope = 2
    ds.save_as(path, enforce_file_format=True)
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))


@pytest.mark.parametrize("change", ["pixels", "study", "patient", "frame", "scale"])
def test_restore_will_not_attach_results_to_other_sources_with_same_uid_and_geometry(tmp_path, change):
    series = scanned_ct(tmp_path)
    store = LocalImportStore(tmp_path / "cache")
    try:
        doc = tmp_path / "review.voxworkspace"
        record = source_manifest(series, store, doc)
        for instance in series.instances:
            replace_value(instance.path, change)
        restored, missing = load_referenced_series({"series": [record]}, doc, store)
        assert missing == [series.series_instance_uid] and not restored.series
    finally:
        store.cleanup()


def test_changed_scan_cannot_be_saved_as_if_it_were_the_original(tmp_path):
    series = scanned_ct(tmp_path)
    store = LocalImportStore(tmp_path / "cache")
    try:
        replace_value(series.instances[-1].path, 'pixels')
        with pytest.raises(ValueError):
            source_manifest(series, store, tmp_path / "review.voxworkspace")
    finally:
        store.cleanup()


def test_rapid_rewrites_do_not_reuse_cached_workspace_digests(tmp_path):
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.workspace_document import SourceDigests

    series = scanned_ct(tmp_path)
    paths = [frame.path for frame in series.instances]
    target = paths[-1]
    info = target.stat()
    # No sleeps. Multiple writes can land in a single Windows clock tick.
    for iteration in range(12):
        frame = next(item for item in series.instances if item.path == target)
        saved = SourceDigests()
        assert saved.digest(frame) == sha256(target.read_bytes()).hexdigest()
        with target.open("r+b") as stream:
            stream.seek(-2, os.SEEK_END)
            stream.write((100 + iteration).to_bytes(2, "little"))
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        assert target.stat().st_size == info.st_size
        with pytest.raises(ValueError):
            SourceDigests(saved.by_revision).digest(frame)
        with pytest.raises(ValueError):
            saved.verify_unchanged()
        series = next(DicomFolderScanner().scan_files(paths, folder=tmp_path, can_publish=lambda: False)).series[0]


def test_original_digest_and_legacy_manifest_survive_relocation(tmp_path):
    series = scanned_ct(tmp_path)
    store = LocalImportStore(tmp_path / "cache")
    try:
        source = tmp_path / "review.voxworkspace"
        record = source_manifest(series, store, source)
        moved = tmp_path / "moved"
        moved.mkdir()
        for signature, instance in zip(record["instances"], series.instances):
            assert signature["content_digest"] == sha256(instance.path.read_bytes()).hexdigest()
            instance.path.rename(moved / instance.path.name)
        for old in (False, True):
            if old:
                for sig in record["instances"]:
                    sig.pop("content_digest")
            restored, missing = load_referenced_series({"series": [record]}, moved / source.name, store)
            assert not missing and len(restored.series[0].instances) == 3
    finally:
        store.cleanup()


@pytest.mark.parametrize("source", ["MR", "enhanced-ct"])
@pytest.mark.parametrize("legacy", [False, True])
def test_capture_with_scanner_modality_restores_only_its_own_frames(tmp_path, source, legacy):
    from basic_images import image, scan
    from test_enhanced_ct import enhanced_ct_dataset
    from test_mr import mr_dataset
    from voxplane.application.view_capabilities import view_capabilities
    from voxplane.core.dicom_scanner import _build_series_record
    from voxplane.core.series_import import merge_import_snapshot

    native = mr_dataset() if source == "MR" else enhanced_ct_dataset()
    def capture():
        result = image(pydicom.uid.SecondaryCaptureImageStorage, native.Modality)
        for key in ("StudyInstanceUID", "SeriesInstanceUID", "PatientID", "PatientName"):
            setattr(result, key, getattr(native, key))
        return result

    snapshot = scan(tmp_path / "study", native, capture())
    groups = snapshot.series
    assert len(groups) == (2 if source == "MR" else 3)
    if source != "MR":
        assert all(s.phase_identifiers == (1, 2) for s in groups if not s.instances[0].image_facts)
    if legacy:
        # Older builds used a single, spatially sorted presentation stack.
        # Feed the original file/frame order to the old stable sort.
        values = [item for group in groups for item in group.instances]
        values.sort(key=lambda item: (item.path, item.frame_index or 0))
        groups = [_build_series_record(values)]
    store = LocalImportStore(tmp_path / "store")
    try:
        path = tmp_path / "mixed.vxp"
        doc = {"series": [source_manifest(s, store, path) for s in groups]}
        loaded, missing = load_referenced_series(doc, path, store)
        assert not missing
        current = {s.series_instance_uid: s for s in loaded.series}
        assert current == {s.series_instance_uid: s for s in groups}
        raw = native.SeriesInstanceUID
        caps = view_capabilities(current[raw])
        assert caps.presentation_only and not caps.permits("mpr") and caps.partial == legacy
        # Supplement the restored workspace and check the exact file/frame
        # identities. The incoming capture must never replace any stored slice.
        old = {item.frame_identity for group in groups for item in group.instances}
        supplement = scan(tmp_path / "later", capture())
        update = merge_import_snapshot(supplement, current)
        current.update({s.series_instance_uid: s for s in update.series})
        assert set(current) == {s.series_instance_uid for s in groups}
        actual = [i.frame_identity for s in current.values() for i in s.instances]
        assert len(actual) == len(old) + 1
        assert set(actual) == old | {supplement.series[0].instances[0].frame_identity}
        if legacy:
            signatures = doc["series"][0]["instances"]
            signatures[0], signatures[1] = signatures[1], signatures[0]
            with pytest.raises(ValueError):
                load_referenced_series(doc, path, store)
            signatures[0], signatures[1] = signatures[1], signatures[0]
            if source == "enhanced-ct":
                first = signatures.pop(0)
                with pytest.raises(ValueError):
                    load_referenced_series(doc, path, store)
                signatures.insert(0, first)
        # Same identifiers, changed pixels. No legacy fallback may accept it.
        replace_value(tmp_path / "study" / "image-0.dcm", "pixels")
        _, missing = load_referenced_series(doc, path, store)
        assert missing and (raw in missing) == legacy
    finally:
        store.cleanup()


def finish(doc):
    wait_until(lambda: not doc.busy, timeout=6000)
    assert not doc.isError, doc.message


def test_stale_writer_must_keep_edits_and_offer_save_as(qt_app, tmp_path):
    first, _ = populated_app(tmp_path)
    second = AppController(DicomImageProvider(), settings_path=False)
    a, b = first.workspaceDocumentController, second.workspaceDocumentController
    path = tmp_path / "shared.voxworkspace"
    try:
        assert a.save_to(path)
        finish(a)
        assert b.restore_from(path)
        finish(b)
        draw_length(first.workspaceController.activeViewport)
        first.workspaceController.activeTab.historyController.capture()
        assert a.save()
        finish(a)
        latest = path.read_bytes()
        assert b"length_mm" in latest
        b.mark_dirty()
        b.save()
        wait_until(lambda: not b.busy)
        assert path.read_bytes() == latest
        assert b.dirty and b.isError and "另存" in b.message
        assert b.save_to(tmp_path / "separate.voxworkspace")
        finish(b)
        assert b.save()
        finish(b)
        assert path.read_bytes() == latest
        assert b"length_mm" not in Path(b.path).read_bytes()
    finally:
        second.shutdown()
        first.shutdown()


@pytest.mark.parametrize("action", ["rewrite", "delete", "locked"])
def test_save_checks_previous_manual_copy_even_with_unchanged_stat_or_lock(qt_app, tmp_path, action):
    app, _ = populated_app(tmp_path)
    doc = app.workspaceDocumentController
    path = tmp_path / "manual.voxworkspace"
    lock = QLockFile(str(path) + ".lock")
    try:
        assert doc.save_to(path)
        finish(doc)
        stat = path.stat()
        if action == "rewrite":
            payload = path.read_bytes()
            path.write_bytes(payload.replace(b'"width":300', b'"width":301', 1))
            assert path.read_bytes() != payload and path.stat().st_size == len(payload)
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        elif action == "delete":
            path.unlink()
        else:
            assert lock.tryLock(0)
        expected = path.read_bytes() if path.exists() else None
        doc.mark_dirty()
        doc.save()
        wait_until(lambda: not doc.busy)
        assert doc.isError and doc.dirty and "另存" in doc.message
        assert (path.read_bytes() if path.exists() else None) == expected
        if action == "locked":
            lock.unlock()
            assert doc.save()
            finish(doc)
    finally:
        if lock.isLocked():
            lock.unlock()
        app.shutdown()


def test_six_enhanced_frames_in_two_series_hash_their_physical_file_once(monkeypatch, tmp_path):
    from test_enhanced_ct import save_and_scan
    from voxplane.core import workspace_document as model

    path, snapshot = save_and_scan(tmp_path)
    assert len(snapshot.series) == 2
    store = LocalImportStore(tmp_path / "cache")
    digests = model.SourceDigests()
    reads = []
    original = model.file_digest

    def hash_file(stream, algorithm):
        reads.append(Path(stream.name))
        return original(stream, algorithm)

    monkeypatch.setattr(model, "file_digest", hash_file)
    try:
        for attempt in range(2):
            records = [source_manifest(s, store, tmp_path / "source.voxworkspace", digests=digests)
                       for s in snapshot.series]
            # Each display group can also open the full cycle independently.
            # All six source frames must occur once per manifest, partitioned 3+3.
            for record in records:
                assert len(record["instances"]) == 6
                assert [len(p["instances"]) for p in record["phases"]] == [3, 3]
                assert sorted(i for p in record["phases"] for i in p["instances"]) == list(range(6))
            assert {i["content_digest"] for r in records for i in r["instances"]} == {sha256(path.read_bytes()).hexdigest()}
            assert reads == [path]
            digests = model.SourceDigests(digests.by_revision)
        for record in records:
            restored, missing = load_referenced_series({"series": [record]}, tmp_path / "source.voxworkspace", store)
            assert not missing and len(restored.series) == 1
            assert restored.series[0].supports_four_d
            assert restored.series[0].phase_identifiers == (1, 2)
    finally:
        store.cleanup()


def test_large_manifest_hashes_in_bounded_batches_and_keeps_order(tmp_path, monkeypatch):
    from collections import Counter
    from threading import Lock, get_ident
    from test_local_import import make_series
    from voxplane.core import workspace_document as model

    series = make_series(tmp_path, 48)
    store = LocalImportStore(tmp_path / "cache")
    original = model.file_digest
    path = tmp_path / "test.voxworkspace"
    reads, workers = Counter(), set()
    gate, guard = Event(), Lock()

    def read(stream, algorithm):
        with guard:
            reads[Path(stream.name)] += 1
            workers.add(get_ident())
            if len(workers) >= 2:
                gate.set()
        assert gate.wait(3), "all source files were hashed serially"
        return original(stream, algorithm)

    monkeypatch.setattr(model, "file_digest", read)
    try:
        manifest = source_manifest(series, store, path)
        expected = Counter(i.path for i in series.instances)
        assert reads == expected and 2 <= len(workers) <= 4
        assert [i["content_digest"] for i in manifest["instances"]] == [
            sha256(i.path.read_bytes()).hexdigest() for i in series.instances]
        reads.clear()
        workers.clear()
        gate.clear()
        snapshot, missing = load_referenced_series({"series": [manifest]}, path, store)
        assert not missing and len(snapshot.series[0].instances) == 48
        assert reads == expected and 2 <= len(workers) <= 4
    finally:
        store.cleanup()


def test_restore_rechecks_earlier_file_after_hashing_final_image(tmp_path, monkeypatch):
    from voxplane.core import workspace_document as model

    series = scanned_ct(tmp_path)
    store = LocalImportStore(tmp_path / "cache")
    path = tmp_path / "test.voxworkspace"
    original = model.file_digest
    seen = []

    def read(stream, algorithm):
        result = original(stream, algorithm)
        seen.append(Path(stream.name))
        if len(seen) == len(series.instances):
            replace_value(seen[0], "pixels")
        return result

    try:
        manifest = source_manifest(series, store, path)
        monkeypatch.setattr(model, "file_digest", read)
        with pytest.raises(ValueError):
            load_referenced_series({"series": [manifest]}, path, store)
        assert len(seen) == len(series.instances) > 1
    finally:
        store.cleanup()


def test_large_manifest_honours_cancellation_while_hashing(tmp_path, monkeypatch):
    from test_local_import import make_series
    from voxplane.core import workspace_document as model
    from voxplane.core.local_import import ImportCancelled

    series = make_series(tmp_path, 48)
    store = LocalImportStore(tmp_path / "cache")
    cancelled = Event()
    reads = []
    original = model.file_digest

    def read(stream, algorithm):
        reads.append(stream.name)
        cancelled.set()
        return original(stream, algorithm)

    monkeypatch.setattr(model, "file_digest", read)
    try:
        with pytest.raises(ImportCancelled):
            source_manifest(series, store, tmp_path / "test.voxworkspace",
                            digests=model.SourceDigests(cancelled=cancelled.is_set))
        assert 1 <= len(reads) <= 4
    finally:
        store.cleanup()


def test_mutation_during_hash_does_not_publish_a_source_digest(monkeypatch, tmp_path):
    from voxplane.core import workspace_document as model
    series = scanned_ct(tmp_path)
    instance = series.instances[1]
    digests = model.SourceDigests()
    original = model.file_digest

    def hash_then_swap(stream, algorithm):
        result = original(stream, algorithm)
        replace_value(instance.path, "pixels")
        return result

    monkeypatch.setattr(model, "file_digest", hash_then_swap)
    with pytest.raises(ValueError):
        digests.digest(instance)
    assert not digests.by_revision


@pytest.mark.parametrize("action", ["new_target", "replace", "same_stat", "source"])
def test_workspace_rechecks_external_changes_while_flushing(monkeypatch, tmp_path, qt_app, action):
    from isotome_core import utils

    app, series = populated_app(tmp_path)
    doc = app.workspaceDocumentController
    path = tmp_path / "shared.voxworkspace"
    if action != "new_target":
        path.write_bytes(b"previous")
    release, entered = Event(), Event()
    sync = utils.os.fsync

    def held_flush(fd):
        sync(fd)
        if not entered.is_set():
            entered.set()
            assert release.wait(10)

    try:
        doc.mark_dirty()
        with monkeypatch.context() as m:
            m.setattr(utils.os, "fsync", held_flush)
            assert doc.save_to(path)
            assert entered.wait(5)
            if action == "source":
                replace_value(series.instances[0].path, "pixels")
            elif action == "same_stat":
                before = path.stat()
                path.write_bytes(b"external")
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            else:
                other = tmp_path / "other"
                other.write_bytes(b"another session")
                other.replace(path)
            expected = path.read_bytes()
            release.set()
            wait_until(lambda: not doc.busy)
        assert path.read_bytes() == expected
        assert not list(tmp_path.glob(".isotome-*"))
        assert doc.isError and doc.dirty
    finally:
        release.set()
        app.shutdown()
