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


@pytest.mark.parametrize("source", ["MR", "enhanced-ct", "interleaved-ct"])
@pytest.mark.parametrize("legacy", [False, True])
def test_capture_with_scanner_modality_restores_only_its_own_frames(tmp_path, source, legacy):
    from basic_images import image, scan
    from test_enhanced_ct import enhanced_ct_dataset
    from test_mr import mr_dataset
    from voxplane.application.view_capabilities import view_capabilities
    from voxplane.core.dicom_scanner import _build_series_record
    from voxplane.core.series_import import merge_import_snapshot

    native = mr_dataset() if source == "MR" else enhanced_ct_dataset()
    if source == "interleaved-ct":
        # Place the second time point first at one shared z position only.
        order = [0, 4, 1, 2, 3, 5]
        native.PixelData = native.pixel_array[order].tobytes()
        native.PerFrameFunctionalGroupsSequence = [native.PerFrameFunctionalGroupsSequence[i] for i in order]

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
            if source != "MR":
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


def _reused_uids(tmp_path, mode):
    from test_four_d import _cross_series_four_d, _scan_series
    from test_series_sidebar import phantom_series
    from voxplane.core.workspace_document import _validate_phase_manifest

    folder = tmp_path / "source"
    folder.mkdir()
    if mode == "phase":
        _cross_series_four_d(folder)
    else:
        phantom_series(folder, 1, "A", "1.2.3.1", "20261201")
        phantom_series(folder, 2, "B" if mode == "study" else "A",
                       "1.2.3.2" if mode == "study" else "1.2.3.1", "20261201")
    # Some archives recycle both UIDs for slice #N in each series.
    # Every physical object below has a different payload and file digest.
    for series in _scan_series(folder):
        for n, item in enumerate(series.instances):
            ds = pydicom.dcmread(item.path)
            ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = f"2.25.989.{n+1}"
            ds.PixelData = (ds.pixel_array + series.series_number).tobytes()
            ds.save_as(item.path, enforce_file_format=True)
    records = _scan_series(folder)
    assert len(records) == (3 if mode == "phase" else 2)
    assert sum(len(s.instances) for s in records) == 6
    return records


@pytest.mark.parametrize("mode", ["study", "series", "phase"])
def test_reused_sop_and_media_uids_keep_each_source_series_and_phase(tmp_path, mode):
    from voxplane.core.workspace_document import _validate_phase_manifest
    records = _reused_uids(tmp_path, mode)
    store = LocalImportStore(tmp_path / "cache")
    try:
        path = tmp_path / "series.vxp"
        # Saving only one 4D tab must still persist every linked phase.
        selected = records[:1] if mode == "phase" else records
        for order in (selected, list(reversed(selected))):
            manifests = [source_manifest(s, store, path) for s in order]
            assert sum(len(m["instances"]) for m in manifests) == 6
            for manifest in manifests:
                _validate_phase_manifest(manifest)
            restored, missing = load_referenced_series({"series": manifests}, path, store)
            assert not missing and restored.dicom_file_count == 6
            assert {s.series_instance_uid: s for s in restored.series} == {
                s.series_instance_uid: s for s in selected}
    finally:
        store.cleanup()


@pytest.mark.parametrize("mode", ["study", "series", "phase"])
def test_saved_tabs_keep_pixels_and_measurements_when_source_uids_repeat(qt_app, tmp_path, mode):
    from voxplane.model import DicomFolderScanSnapshot, ImagePoint, MeasurementKind
    import numpy as np

    records = _reused_uids(tmp_path, mode)
    app = AppController(DicomImageProvider(), settings_path=False)
    ws = app.workspaceController
    document = app.workspaceDocumentController
    try:
        snapshot = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records)
        app.panelController.update_series_session(snapshot)
        app.panelController._update_series_record(snapshot)
        path = tmp_path / "roundtrip.vxp"
        if mode == "phase":
            def show(tab, number):
                tab.setPhaseIndex(number)
                wait_until(lambda: tab._current_phase_index == number and tab.voiController._phase_ready
                           and not tab._active_mpr_requests and not tab.voiController.busy)
                expected = 10 * (number + 1) + records[number].series_number
                np.testing.assert_allclose(tab.activeViewport._modality_pixel, expected)

            ws.createTab(records[0].series_instance_uid, "temporal", "4d")
            tab = ws.activeTab
            show(tab, 0)
            show(tab, 1)
            view = tab.activeViewport
            mid = view.measurementController.paste_points(
                [ImagePoint(.5, .5), ImagePoint(2.5, .5), ImagePoint(2, 1.5)],
                view._measurement_context(1, .1, kind=MeasurementKind.FREEHAND))
            assert mid
            assert document.save_to(path)
            finish(document)
            assert document.restore_from(path)
            finish(document)
            restored = ws.activeTab
            assert restored is not tab
            wait_until(lambda: restored.voiController._phase_ready and not restored._active_mpr_requests)
            assert restored._current_phase_index == 1
            assert mid in restored.activeViewport._measure_controller._measurements
            for number in (1, 2, 0, 1):
                show(restored, number)
        else:
            markers = {}
            for series in records:
                uid = series.series_instance_uid
                ws.createTab(uid, "CT", "2d")
                view = ws.activeViewport
                wait_until(lambda: view.loadState == "ready" and not view.render_pending)
                markers[uid] = (draw_length(view), view._modality_pixel.copy())
            assert not np.array_equal(*(item[1] for item in markers.values()))
            assert document.save_to(path)
            finish(document)
            assert document.restore_from(path)
            finish(document)
            assert len(ws.tabs) == 2
            seen = set()
            for tab in tuple(ws._tab_dict.values()):
                ws.activateTabId(tab.tab_config.tab_id)
                view = ws.activeViewport
                wait_until(lambda: view.loadState == "ready" and not view.render_pending)
                uid = view.viewport_config.series_uid
                seen.add(uid)
                mid, pixels = markers[uid]
                assert list(view._measure_controller._measurements) == [mid]
                np.testing.assert_array_equal(view._modality_pixel, pixels)
            assert seen == set(markers)
    finally:
        app.shutdown()


@pytest.mark.parametrize("kind", ["same", "other-echo", "old-multi-echo", "capture"])
def test_mr_before_echo_grouping_preserves_its_source_when_supplemented(qt_app, tmp_path, kind):
    from basic_images import image
    from test_mr import write_mr_series
    from PySide6.QtCore import QUrl
    from voxplane.core.dicom_scanner import DicomFolderScanner, _build_series_record

    def echo(ds, index):
        if kind == "other-echo" and index == 3 or kind == "old-multi-echo" and index == 1:
            ds.EchoTime = 20

    folder = tmp_path / "old-mr"
    write_mr_series(folder, count=4, change=echo)
    paths = [folder / f"{i}.dcm" for i in range(4)]
    scanned = next(DicomFolderScanner().scan_files(paths[:3], folder=folder, can_publish=lambda: False))
    old = _build_series_record([i for group in scanned.series for i in group.instances])
    uid = old.series_instance_uid
    if kind == "capture":
        capture = image(pydicom.uid.SecondaryCaptureImageStorage, "MR")
        source = pydicom.dcmread(paths[0])
        for key in ("StudyInstanceUID", "SeriesInstanceUID", "PatientID", "PatientName"):
            setattr(capture, key, getattr(source, key))
        capture.save_as(paths[3], enforce_file_format=True)

    app = AppController(DicomImageProvider(), settings_path=False)
    ws, panel, doc = app.workspaceController, app.panelController, app.workspaceDocumentController
    try:
        from dataclasses import replace
        snapshot = replace(scanned, series=[old])
        panel.update_series_session(snapshot)
        panel._update_series_record(snapshot)
        ws.createTab(uid, "MR", "2d")
        wait_until(lambda: ws.activeViewport.loadState == "ready" and not ws.activeViewport.render_pending)
        mid = draw_length(ws.activeViewport)
        expected = ws.activeViewport._modality_pixel.copy()

        def round_trip(name):
            path = tmp_path / name
            assert doc.save_to(path)
            finish(doc)
            assert doc.restore_from(path)
            finish(doc)
            wait_until(lambda: ws.activeViewport.loadState == "ready" and not ws.activeViewport.render_pending)

        def verify():
            view = ws.activeViewport
            assert view.viewport_config.series_uid == uid
            assert list(view._measure_controller._measurements) == [mid]
            assert (view._modality_pixel == expected).all()
            catalog = app._series_catalog.snapshot()
            grouped = kind in ("capture", "other-echo")
            assert [i.path for i in catalog[uid].instances] == (paths[:3] if grouped else paths)
            assert len(catalog) == len(panel.seriesItems) == (2 if grouped else 1)
            assert sorted(i.path for s in catalog.values() for i in s.instances) == paths
            if grouped:
                peer, = [s for key, s in catalog.items() if key != uid]
                assert peer.instances[0].path == paths[-1]
                assert bool(peer.instances[0].image_facts) == (kind == "capture")

        round_trip("old.vxp")
        if kind == "capture":
            # When relocating the original files, an unrelated capture may
            # already exist in the selected folder. It was not in the tab.
            store = LocalImportStore(tmp_path / "recovery")
            try:
                path = tmp_path / "old.vxp"
                loaded, missing = load_referenced_series(read_document(path), path, store,
                                                          extra_paths=[paths[-1]])
                assert not missing and loaded.series == [old]
            finally:
                store.cleanup()
        for attempt in range(2):
            assert panel.importUrls([QUrl.fromLocalFile(str(paths[-1]))])
            wait_until(lambda: not panel.scanning and not ws.activeViewport.render_pending)
            assert not panel.importError, panel.statusMessage
            verify()
            round_trip(f"extended-{attempt}.vxp")
            verify()
    finally:
        app.shutdown()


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


def test_saved_stack_rejects_invalid_reset_position_and_window(qt_app, tmp_path):
    from voxplane.core.workspace_document import read_document, validate_document
    from voxplane.model import WindowLevel

    app, _ = populated_app(tmp_path)
    try:
        path = tmp_path / "reset.voxworkspace"
        manager = app.workspaceDocumentController
        assert manager.save_to(path)
        finish(manager)
        document = read_document(path)
        state = next(v for v in document["tabs"][0]["views"].values() if "image" in v)
        initial = dict(index=0, window=WindowLevel(40, 400), preferVoiLut=True)
        for override in ({"index": True}, {"index": -1}, {"index": 3}, {"window": "HU"},
                         {"window": WindowLevel(1, 0)}, {"window": WindowLevel(float("inf"), 2)},
                         {"preferVoiLut": 1}):
            state["stackReset"] = dict(initial, **override)
            with pytest.raises(ValueError):
                validate_document(document)
    finally:
        app.shutdown()
