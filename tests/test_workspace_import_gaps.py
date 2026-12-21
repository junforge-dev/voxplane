"""Opening a saved incomplete study must not turn a regular subset into a volume."""
from zipfile import ZipFile

import pytest
from pydicom import uid

from basic_images import image
from test_bulk_import import dismiss_import_result
from test_dicom_tags import qt_app, wait_until
from test_multiframe_review import committed
from test_pacs_qml import scene
from test_tag_qml import click, find
from test_workspace_persistence import draw_length
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.local_import import LocalImportStore
from voxplane.core.series_import import merge_import_snapshot
from voxplane.core.volume_manager import VolumeBuildError, VolumeManager
from voxplane.core.workspace_document import (
    FORMAT, VERSION, load_referenced_series, read_document, source_manifest, validate_document,
)
from voxplane.core.workspace_state import dumps


def _scan(files, root):
    return next(DicomFolderScanner().scan_files(files, folder=root, can_publish=lambda: False))


def _source(folder, z, kind):
    ds = image(uid.CTImageStorage if kind == "CT" else uid.DigitalXRayImageStorageForPresentation, kind)
    ds.StudyInstanceUID = "2.25.25"
    ds.SeriesInstanceUID = "2.25.30"
    ds.FrameOfReferenceUID = "2.25.31"
    ds.InstanceNumber = z + 1
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    ds.ImagePositionPatient = [0, 0, z]
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.PixelSpacing, ds.SliceThickness = [1, 1], 1
    if kind == "CT":
        ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = 1, -1024, "HU"
    path = folder / f"{z}.dcm"
    ds.save_as(path, enforce_file_format=True)
    return path


def _document(manifest):
    return dict(format=FORMAT, version=VERSION, series=[manifest], tabs=[])


@pytest.mark.parametrize("invalid", ["mask", "hash", "legacy", "duplicate", "unbound", "no-digest", "wrong-frame"])
def test_repair_proof_needs_a_real_matching_header_and_verified_file(tmp_path, invalid):
    from hashlib import sha256

    original = _source(tmp_path, 1, "CT")
    broken = tmp_path / "broken.dcm"
    broken.write_bytes(original.read_bytes().replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX"))
    valid = _scan([_source(tmp_path, 0, "CT"), original], tmp_path).series[0]
    store = LocalImportStore()
    try:
        doc = tmp_path / "tampered.voxworkspace"
        record = source_manifest(valid, store, doc)
        digest = sha256(broken.read_bytes()).hexdigest()
        proof = next(iter(_scan([broken], tmp_path).unreadable_evidence))[-1]
        entry = [1, proof]
        record["repairedHeaders"] = [entry]
        if invalid == "mask":
            entry[1] = f"{digest}:1:ffff:{digest}"
        elif invalid == "hash":
            entry[1] = f"{digest}:1:0001:{'?' * 64}"
        elif invalid == "legacy":
            entry[1] = digest
        elif invalid == "duplicate":
            record["repairedHeaders"].append(entry)
        elif invalid == "no-digest":
            record["instances"][1].pop("content_digest")
        elif invalid == "unbound":
            entry[0] = 2
        else:
            entry[0] = 0
        with pytest.raises(ValueError):
            load_referenced_series(validate_document(_document(record)), doc, store)
    finally:
        store.cleanup()


def _save_gap_with_evidence(store, doc, files, *, legacy=None):
    from hashlib import sha256
    from isotome_core.series_import import SeriesImportIndex

    index = SeriesImportIndex()
    index.accept(_scan(files, doc.parent))
    if index:
        manifest = source_manifest(index["2.25.30"], store, doc)
        document = _document(manifest)
        entries = manifest["unreadableEvidence"]
    else:
        entries = list(map(list, index.pending_evidence))
        document = dict(format=FORMAT, version=VERSION, series=[], tabs=[],
                        pendingSources=list(map(list, index.pending_sources)), pendingEvidence=entries)
    if legacy == "absent":
        entries.clear()
    elif legacy:
        entries[0][-1] = sha256(files[-1].read_bytes()).hexdigest() if legacy == "matching" else "a" * 64
    doc.write_bytes(dumps(validate_document(document)))
    return read_document(doc)


@pytest.mark.parametrize("row", [True, False])
@pytest.mark.parametrize("legacy", [None, "matching"])
def test_workspace_gap_cannot_be_repaired_by_a_different_position(tmp_path, row, legacy):
    from isotome_core.series_import import SeriesImportIndex
    from pydicom import dcmread

    files = [_source(tmp_path, z, "CT") for z in range(5)]
    actual = dcmread(files[1])
    broken = files[1].read_bytes().replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX")
    files[1].write_bytes(broken)
    other = dcmread(files[2])
    other.SOPInstanceUID = other.file_meta.MediaStorageSOPInstanceUID = actual.SOPInstanceUID
    other.InstanceNumber = actual.InstanceNumber
    other.save_as(files[2], enforce_file_format=True)
    doc = tmp_path / "position.voxworkspace"
    store = LocalImportStore()
    try:
        saved = _save_gap_with_evidence(store, doc, files[:2] if row else [files[1]], legacy=legacy)
        assert saved["version"] == 3 and files[1].name.encode() not in doc.read_bytes()
        restored, missing = load_referenced_series(saved, doc, store)
        assert not missing
        index = SeriesImportIndex()
        index.accept(restored)
        index.accept(merge_import_snapshot(_scan(files[::2], tmp_path), index))
        current = index["2.25.30"]
        assert current.unreadable_instances
        with pytest.raises(VolumeBuildError):
            VolumeManager().get_or_build(current)
    finally:
        store.cleanup()


@pytest.mark.parametrize("change", [
    "unchanged", "other-bytes", "two-failures", "altered-repair", "legacy", "unrelated-copy",
])
def test_repaired_zip_member_must_match_both_failed_and_verified_source_after_reopen(tmp_path, change):
    from hashlib import sha256
    from isotome_core.series_import import SeriesImportIndex
    from pydicom import dcmread

    files = [_source(tmp_path, z, "CT") for z in range(3)]
    doc = tmp_path / "repaired.voxworkspace"
    archive = tmp_path / "study.zip"
    broken = files[1].read_bytes().replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX")

    def pack(*members):
        with ZipFile(archive, "w") as out:
            out.write(files[0], "healthy.dcm")
            for n, member in enumerate(members):
                out.writestr(f"bad-{n}.dcm", member)

    pack(broken)
    store = LocalImportStore()
    try:
        base, = _scan(store.prepare([archive]), tmp_path).series
        manifest = source_manifest(base, store, doc)
        if change == "legacy":
            manifest["unreadableEvidence"][0][-1] = sha256(broken).hexdigest()
        doc.write_bytes(dumps(validate_document(_document(manifest))))
        restored, missing = load_referenced_series(read_document(doc), doc, store)
        assert not missing
        index = SeriesImportIndex()
        index.accept(restored)
        index.accept(merge_import_snapshot(_scan(files[1:], tmp_path), index))
        current = index["2.25.30"]
        assert not current.unreadable_instances
        # A subsequent unrelated merge must keep the proof for the same healthy file.
        index.accept(merge_import_snapshot(_scan([files[2]], tmp_path), index))
        current = index["2.25.30"]
        doc.write_bytes(dumps(validate_document(_document(source_manifest(current, store, doc)))))
    finally:
        store.cleanup()
    extra = []
    if change == "other-bytes":
        pack(broken + b"\x00\x00")
    elif change == "two-failures":
        pack(broken, broken + b"\x00\x00")
    elif change == "altered-repair":
        ds = dcmread(files[1])
        ds.PixelData = bytes(len(ds.PixelData))
        ds.SeriesDescription = "changed"
        ds.save_as(files[1], enforce_file_format=True)
    elif change == "unrelated-copy":
        # Relocation can find another readable object reusing the same UIDs.
        # Only the digest-confirmed replacement belongs in this workspace.
        extra = [tmp_path / "extra.dcm"]
        ds = dcmread(files[1])
        ds.ImagePositionPatient = [0, 0, 7]
        ds.save_as(extra[0], enforce_file_format=True)

    for _ in range(2):
        store = LocalImportStore()
        try:
            saved = read_document(doc)
            loaded, missing = load_referenced_series(saved, doc, store, extra_paths=extra)
            if change == "altered-repair":
                assert missing == ["2.25.30"] and not loaded.series
                assert loaded.unreadable_sources
                return
            assert not missing
            current, = loaded.series
            if change in ("unchanged", "legacy", "unrelated-copy"):
                assert not current.unreadable_instances
                assert VolumeManager().get_or_build(current).modality_pixels.shape[0] == 3
                again = merge_import_snapshot(_scan(store.prepare([archive]), tmp_path),
                                              {current.series_instance_uid: current})
                current, = again.series
                assert not current.unreadable_instances
            else:
                assert current.unreadable_instances
                with pytest.raises(VolumeBuildError):
                    VolumeManager.plan_reconstruction(current)
            doc.write_bytes(dumps(validate_document(_document(source_manifest(current, store, doc)))))
        finally:
            store.cleanup()


@pytest.mark.parametrize("row", [True, False])
@pytest.mark.parametrize("legacy", ["matching", "absent", "different"])
def test_old_workspace_needs_matching_bad_digest_to_add_new_header_evidence(tmp_path, row, legacy):
    from isotome_core.series_import import SeriesImportIndex

    files = [_source(tmp_path, z, "CT") for z in range(3)]
    broken = tmp_path / "bad.dcm"
    broken.write_bytes(files[1].read_bytes().replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX"))
    store = LocalImportStore()
    try:
        doc = tmp_path / "legacy.voxworkspace"
        saved = _save_gap_with_evidence(store, doc, [files[0], broken] if row else [broken], legacy=legacy)
        restored, missing = load_referenced_series(saved, doc, store, extra_paths=[broken])
        assert not missing
        index = SeriesImportIndex()
        index.accept(restored)
        index.accept(merge_import_snapshot(_scan(files, tmp_path), index))
        current = index["2.25.30"]
        assert bool(current.unreadable_instances) == (legacy != "matching")
    finally:
        store.cleanup()


def _incomplete_row(root, modality, *, original_uid="2.25.30", unknown=False):
    from pydicom import dcmread
    from test_mr import mr_dataset

    files = []
    for z in range(5):
        path = root / f"{z}.dcm"
        ds = mr_dataset() if modality == "MR" else dcmread(_source(root, z, "CT"))
        ds.StudyInstanceUID, ds.SeriesInstanceUID = "2.25.25", original_uid
        ds.FrameOfReferenceUID, ds.InstanceNumber = "2.25.31", z + 1
        ds.ImagePositionPatient = [0, 0, z]
        ds.save_as(path, enforce_file_format=True)
        files.append(path)
    originals = [p.read_bytes() for p in files[1::2]]
    for path, raw in zip(files[1::2], originals):
        damaged = raw.replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX")
        if unknown:
            sop = dcmread(path).SOPInstanceUID.encode("ascii")
            damaged = damaged.replace(sop, b" " * len(sop))
        path.write_bytes(damaged)
    series, = _scan(files, root).series
    assert len(series.unreadable_instances) == (1 if unknown else 2)
    return files, originals, series


def test_legacy_mr_and_supplemental_capture_keep_gaps_and_repairs_across_save(tmp_path):
    from dataclasses import replace
    from pydicom import dcmread
    from voxplane.core.series_import import SeriesImportIndex

    files, originals, series = _incomplete_row(tmp_path, "MR")
    original_uid = series.instances[0].series_instance_uid
    # Before echo grouping, the source UID belonged to the MR tab.
    index = SeriesImportIndex({original_uid: replace(series, series_instance_uid=original_uid)})
    capture = dcmread(files[0])
    capture.SOPClassUID = capture.file_meta.MediaStorageSOPClassUID = uid.SecondaryCaptureImageStorage
    capture.SOPInstanceUID = capture.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
    path = tmp_path / "capture.dcm"
    capture.save_as(path, enforce_file_format=True)
    index.accept(merge_import_snapshot(_scan([path], tmp_path), index))
    capture_uid, = set(index) - {original_uid}
    store = LocalImportStore(tmp_path / "store")
    try:
        for remaining in (2, 1, 0):
            doc = tmp_path / f"gap-{remaining}.voxworkspace"
            saved = {"series": [source_manifest(s, store, doc) for s in index.values()]}
            loaded, missing = load_referenced_series(saved, doc, store)
            assert not missing
            index = SeriesImportIndex()
            index.accept(loaded)
            assert set(index) == {original_uid, capture_uid}
            assert [i.path for i in index[capture_uid].instances] == [path]
            assert len(index[original_uid].instances) == 5 - remaining
            assert not any(i.image_facts for i in index[original_uid].instances)
            for record in index.values():
                assert len(record.unreadable_instances) == len(record.unreadable_evidence) == remaining
            if remaining:
                replacement = tmp_path / f"verified-{remaining}.dcm"
                replacement.write_bytes(originals[remaining - 1])
                index.accept(merge_import_snapshot(_scan([replacement], tmp_path), index))
        # A retained archive can still have both original broken files.
        index.accept(merge_import_snapshot(_scan(files[1::2], tmp_path), index))
        assert all(not s.unreadable_instances and not s.unreadable_evidence for s in index.values())
    finally:
        store.cleanup()


@pytest.mark.parametrize("unknown", [False, True])
def test_skipped_row_cannot_be_repaired_by_a_known_good_file_with_the_same_uid(tmp_path, unknown):
    from isotome_core.series_import import SeriesImportIndex
    from pydicom import dcmread

    files, _, series = _incomplete_row(tmp_path, "CT", unknown=unknown)
    if not unknown:
        # An old readable image shares both SOP UIDs with a damaged sibling.
        ds = dcmread(files[0])
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = dcmread(files[1]).SOPInstanceUID
        ds.save_as(files[0], enforce_file_format=True)
        series, = _scan([*files[::2], files[1]], tmp_path).series
        assert series.unreadable_instances == ((ds.SOPInstanceUID, ds.SOPInstanceUID),)
    store = LocalImportStore()
    try:
        target = tmp_path / "shared.voxworkspace"
        document = validate_document(_document(source_manifest(series, store, target)))
        moved = tmp_path / "other"
        moved.mkdir()
        for instance in series.instances:
            instance.path.rename(moved / instance.path.name)
        skipped, missing = load_referenced_series(document, target, store)
        assert missing == [series.series_instance_uid]
        index = SeriesImportIndex()
        index.accept(skipped)
        index.accept(merge_import_snapshot(_scan(sorted(moved.iterdir()), tmp_path), index))
        current = index[series.series_instance_uid]
        with pytest.raises(VolumeBuildError):
            VolumeManager.plan_reconstruction(current)
        assert ("", "") in current.unreadable_instances
    finally:
        store.cleanup()


@pytest.mark.parametrize("version", [1, 2])
def test_new_damage_in_a_skipped_legacy_row_follows_verified_siblings_only(tmp_path, version):
    from isotome_core.series_import import SeriesImportIndex
    from pydicom import dcmread

    files = [_source(tmp_path, z, "CT") for z in range(5)]
    original, = _scan(files, tmp_path).series
    target = tmp_path / "legacy.voxworkspace"
    store = LocalImportStore()
    try:
        manifest = source_manifest(original, store, target)
        document = validate_document(dict(_document(manifest), version=version))
        assert document["version"] == 2
        extra = _source(tmp_path, 9, "CT")
        ds = dcmread(extra)
        ds.SeriesInstanceUID = "2.25.77"
        ds.save_as(extra, enforce_file_format=True)
        originals = {path: path.read_bytes() for path in files[1::2]}
        for path in [*originals, extra]:
            path.write_bytes(path.read_bytes().replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX"))
        skipped, missing = load_referenced_series(document, target, store, extra_paths=[extra])
        assert missing == [original.series_instance_uid]
        index = SeriesImportIndex()
        index.accept(skipped)
        assert {item[1] for item in index.pending_sources} == {"2.25.30"}
        index.accept(merge_import_snapshot(_scan(files[::2], tmp_path), index))
        with pytest.raises(VolumeBuildError):
            VolumeManager.plan_reconstruction(index["2.25.30"])
        for path, raw in originals.items():
            path.write_bytes(raw)
        index.accept(merge_import_snapshot(_scan(files[1::2], tmp_path), index))
        VolumeManager.plan_reconstruction(index["2.25.30"])
    finally:
        store.cleanup()


@pytest.mark.parametrize("modality,other_row", [("CT", False), ("CT", True), ("MR", False), ("MR", True)])
def test_skip_missing_preserves_known_gaps_before_any_good_file_returns(qt_app, tmp_path, modality, other_row):
    from pydicom import dcmread
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider

    files, originals, series = _incomplete_row(tmp_path, modality)
    display_uid = series.series_instance_uid
    assert (display_uid != "2.25.30") == (modality == "MR")
    selected = files.copy()
    if other_row:
        other = _source(tmp_path, 7, "CT")
        ds = dcmread(other)
        ds.SeriesInstanceUID = "2.25.52"
        ds.save_as(other, enforce_file_format=True)
        selected.append(other)

    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        manager = app.workspaceDocumentController
        doc = tmp_path / "incomplete.voxworkspace"
        app.panelController._handle_scan_process(_scan(selected, tmp_path), final=True)
        assert manager.save_to(doc)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        saved = doc.read_bytes()
        moved = tmp_path / "moved"
        moved.mkdir()
        for path in files[::2]:
            path.rename(moved / path.name)
        assert manager.restore_from(doc)
        wait_until(lambda: not manager.busy)
        assert manager.hasMissingSources
        manager.skipMissing()
        wait_until(lambda: not manager.busy)
        assert not manager.hasMissingSources and manager.dirty
        assert doc.read_bytes() == saved
        skipped = app._series_catalog.snapshot()
        assert set(skipped) == ({"2.25.52"} if other_row else set())
        assert skipped.pending_sources == {("2.25.25", "2.25.30", *pair) for pair in series.unreadable_instances}
        assert skipped.pending_evidence == {("2.25.25", "2.25.30", *item) for item in series.unreadable_evidence}

        partial = tmp_path / "partial.voxworkspace"
        assert manager.save_to(partial)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        assert read_document(partial)["version"] == 3
        assert manager.restore_from(partial)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        restored = app._series_catalog.snapshot()
        assert restored.pending_evidence == skipped.pending_evidence
        incoming = _scan(sorted(moved.iterdir()), tmp_path)
        restored.accept(merge_import_snapshot(incoming, restored))
        current = restored[display_uid]
        assert current.unreadable_instances == series.unreadable_instances
        assert not restored.pending_sources
        with pytest.raises(VolumeBuildError):
            VolumeManager.plan_reconstruction(current)
        for path, original in zip(files[1::2], originals):
            path.write_bytes(original)
        restored.accept(merge_import_snapshot(_scan(files[1::2], tmp_path), restored))
        assert not restored[display_uid].unreadable_instances
        VolumeManager.plan_reconstruction(restored[display_uid])
        assert doc.read_bytes() == saved
    finally:
        app.shutdown()


@pytest.mark.parametrize("mode", ["raw", "verified-sibling", "unbound"])
def test_legacy_v3_missing_group_uses_only_identifiable_series(qt_app, tmp_path, mode):
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider

    raw_uid = "1.2.840.999.21"
    files, _, series = _incomplete_row(tmp_path, "CT" if mode == "raw" else "MR", original_uid=raw_uid)
    target = tmp_path / "old.voxworkspace"
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        manager = app.workspaceDocumentController
        manifest = source_manifest(series, app.panelController._import_store, target)
        manifest.pop("unreadableGroup", None)
        document = _document(manifest)
        if mode == "verified-sibling":
            document["tabs"] = [dict(type="tag", label="Saved", closedId="saved-tags", series=[manifest["uid"]])]
        target.write_bytes(dumps(validate_document(document)))
        previous = _source(tmp_path, 7, "CT")
        app.panelController._handle_scan_process(_scan([previous], tmp_path), final=True)
        previous_record = app._series_catalog.get_series("2.25.30")
        moved = tmp_path / "private-source-folder"
        moved.mkdir()
        for path in files[::2]:
            if mode != "verified-sibling" or path != files[0]:
                path.rename(moved / path.name)
        assert manager.restore_from(target)
        wait_until(lambda: not manager.busy)
        assert manager.hasMissingSources
        manager.skipMissing()
        wait_until(lambda: not manager.busy)
        if mode == "unbound":
            assert manager.hasMissingSources and manager.isError
            assert app._series_catalog.get_series("2.25.30") is previous_record
            assert "定位" in manager.message
            assert all(word not in manager.message for word in (tmp_path.name, raw_uid, series.series_instance_uid))
            assert manager.restore_from(target, extra_paths=[moved])
            wait_until(lambda: not manager.busy)
            assert not manager.isError and not manager.hasMissingSources
            current = app._series_catalog.get_series(series.series_instance_uid)
        else:
            index = app._series_catalog.snapshot()
            assert not manager.hasMissingSources
            assert {entry[:2] for entry in index.pending_sources} == {
                ("" if mode == "raw" else "2.25.25", raw_uid)}
            if mode == "verified-sibling":
                partial = tmp_path / "partial.voxworkspace"
                assert manager.save_to(partial)
                wait_until(lambda: not manager.busy)
                assert not manager.isError, manager.message
                saved = partial.read_bytes()
                upgraded, = read_document(partial)["series"]
                assert upgraded["unreadableGroup"] == ["2.25.25", raw_uid]
                assert upgraded["instances"] == manifest["instances"]
                files[0].rename(moved / files[0].name)
                assert manager.restore_from(partial)
                wait_until(lambda: not manager.busy)
                manager.skipMissing()
                wait_until(lambda: not manager.busy)
                assert not manager.hasMissingSources and manager.closedTabCount == 1
                index = app._series_catalog.snapshot()
            incoming = merge_import_snapshot(_scan(sorted(moved.iterdir()), tmp_path), index)
            app.panelController._handle_scan_process(incoming, final=True)
            current = app._series_catalog.get_series(series.series_instance_uid)
            if mode == "verified-sibling":
                assert not manager.reopenLastClosed()
                assert not manager.save_to(partial)
                assert partial.read_bytes() == saved
        assert current.unreadable_instances == series.unreadable_instances
        with pytest.raises(VolumeBuildError):
            VolumeManager.plan_reconstruction(current)
    finally:
        app.shutdown()


@pytest.mark.parametrize("group", [None, [], ["2"], [1, "2"], ["1", ""], ["1", "../x"], ["1", "2", "3"]])
def test_invalid_incomplete_source_group_is_rejected(tmp_path, group):
    _, _, series = _incomplete_row(tmp_path, "CT")
    record = source_manifest(series, LocalImportStore(), tmp_path / "row.voxworkspace")
    with pytest.raises(ValueError):
        validate_document(_document(dict(record, unreadableGroup=group)))


def test_incomplete_group_must_match_the_verified_source(tmp_path):
    _, _, series = _incomplete_row(tmp_path, "MR")
    target = tmp_path / "row.voxworkspace"
    store = LocalImportStore()
    try:
        record = source_manifest(series, store, target)
        record["unreadableGroup"] = ["2.25.25", series.series_instance_uid]
        with pytest.raises(ValueError) as raised:
            load_referenced_series(validate_document(_document(record)), target, store)
        assert raised.value.args[0].key == "results.changedSource"
    finally:
        store.cleanup()


def test_a_non_derived_series_uid_cannot_assign_its_gaps_to_a_different_group(tmp_path):
    _, _, series = _incomplete_row(tmp_path, "CT", original_uid="1.2.840.998.51")
    record = source_manifest(series, LocalImportStore(), tmp_path / "missing.voxworkspace")
    record["unreadableGroup"] = ["2.25.25", "1.2.840.998.99"]
    with pytest.raises(ValueError):
        validate_document(_document(record))


@pytest.mark.parametrize("mode", ["archive", "relocation", "lost-study", "new-study", "retry", "unrelated"])
def test_pending_rescan_keeps_distinct_same_uid_failures_without_a_sidebar_row(tmp_path, mode):
    from pydicom import dcmread
    from isotome_core.series_import import SeriesImportIndex

    def broken(path, *, drop_study=False, study="2.25.25", series="2.25.30"):
        ds = dcmread(path)
        ds.StudyInstanceUID, ds.SeriesInstanceUID = study, series
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = "2.25.506"
        ds.save_as(path, enforce_file_format=True)
        raw = path.read_bytes()
        tag = b"\x20\x00\x0d\x00UI" if drop_study else b"\x28\x00\x10\x00US"
        damaged = raw.replace(tag, tag[:4] + b"XX")
        assert raw != damaged
        path.write_bytes(damaged)
        return raw

    first = _source(tmp_path, 3, "CT")
    original = broken(first, drop_study=mode == "lost-study")
    sibling = _source(tmp_path, 7, "CT")
    ds = dcmread(sibling)
    ds.SeriesInstanceUID = "2.25.52"
    ds.save_as(sibling, enforce_file_format=True)
    archive = tmp_path / "study.zip"
    with ZipFile(archive, "w") as out:
        out.write(sibling, sibling.name)
        out.write(first, first.name)

    def save(index, store):
        manifest = source_manifest(index["2.25.52"], store, doc)
        manifest_doc = dict(_document(manifest), pendingSources=list(map(list, index.pending_sources)),
                            pendingEvidence=list(map(list, index.pending_evidence)))
        doc.write_bytes(dumps(validate_document(manifest_doc)))

    doc = tmp_path / "pending.voxworkspace"
    store, index = LocalImportStore(), SeriesImportIndex()
    try:
        index.accept(_scan(store.prepare([archive]), tmp_path))
        assert len(index.pending_evidence) == 1
        save(index, store)
    finally:
        store.cleanup()

    # The one saved, readable series is unchanged. Only the previously
    # unrepresented series has a new damaged file under the same SOP pair.
    folder = tmp_path / "relink"
    folder.mkdir()
    second = _source(folder, 4, "CT")
    broken(second, drop_study=mode == "new-study", study="2.25.26" if mode == "unrelated" else "2.25.25")
    if mode == "retry":
        second.write_bytes(first.read_bytes())
    unrelated = _source(folder, 8, "CT")
    broken(unrelated, series="2.25.700")
    with ZipFile(archive, "w") as out:
        out.write(sibling, sibling.name)
        if mode == "archive":
            out.write(second, second.name)
    collision = mode not in ("unrelated", "retry")
    for attempt in range(2):
        store, index = LocalImportStore(), SeriesImportIndex()
        try:
            extra = [folder] if not attempt and mode != "archive" else []
            loaded, missing = load_referenced_series(read_document(doc), doc, store, extra_paths=extra)
            assert not missing
            index.accept(loaded)
            assert set(index) == {"2.25.52"} and not index["2.25.52"].unreadable_instances
            assert {entry[1] for entry in index.pending_sources} == {"2.25.30"}
            assert len(index.pending_evidence) == (2 if collision else 1)
            save(index, store)
        finally:
            store.cleanup()

    first.write_bytes(original)
    readable = [_source(tmp_path, z, "CT") for z in range(3)] + [first]
    index.accept(merge_import_snapshot(_scan(readable, tmp_path), index))
    current = index["2.25.30"]
    if collision:
        assert ("", "") in current.unreadable_instances
        with pytest.raises(VolumeBuildError):
            VolumeManager.plan_reconstruction(current)
    else:
        assert not current.unreadable_instances
        VolumeManager.plan_reconstruction(current)


@pytest.mark.parametrize("source,evidence", [
    (None, []), ([["1", "2"]], []), ([["", "", "", ""]], []),
    ([["", "2", "3", ""]], []), ([["x", "2", "", ""]], []),
    ([["", "1" * 129, "", ""]], []), ([["", "2", "../a", "../a"]], []),
    ([["", "2", "", ""]], None), ([["", "2", "", ""]], [["", "2", "", "", "abc"]]),
    ([["", "2", "", ""]], [["1", "2", "", "", "f" * 64]]),
    ([["", "2", "", ""], ["", "2", "", ""]], []),
    ([["", "2", "", ""]], [[[], "2", "", "", "f" * 64]]),
    ([], [["1", "2", "3", "3", "f" * 64]]),
])
def test_pending_source_schema_rejects_invalid_or_unbound_evidence(source, evidence):
    with pytest.raises(ValueError):
        validate_document(dict(format=FORMAT, version=VERSION, series=[], tabs=[],
                               pendingSources=source, pendingEvidence=evidence))


@pytest.mark.parametrize("study", ["", "2.25.25", "2.25.26"])
def test_pending_relink_applies_only_to_matching_groups_and_keeps_collisions(tmp_path, study):
    from isotome_core.series_import import SeriesImportIndex

    series, = _scan([_source(tmp_path, z, "CT") for z in range(3)], tmp_path).series
    store = LocalImportStore()
    try:
        path = tmp_path / "pending.voxworkspace"
        source = [study, "2.25.30", "2.25.1", "2.25.1"]
        document = _document(source_manifest(series, store, path))
        document.update(pendingSources=[source], pendingEvidence=[[*source, c * 64] for c in "ab"])
        snapshot, missing = load_referenced_series(validate_document(document), path, store)
        assert not missing
        index = SeriesImportIndex()
        index.accept(snapshot)
        current = index["2.25.30"]
        if study == "2.25.26":
            assert index.pending_sources == {tuple(source)}
            assert len(index.pending_evidence) == 2
            assert not current.unreadable_instances
            VolumeManager.plan_reconstruction(current)
        else:
            assert not index.pending_sources and not index.pending_evidence
            assert ("", "") in current.unreadable_instances
            with pytest.raises(VolumeBuildError):
                VolumeManager.plan_reconstruction(current)
    finally:
        store.cleanup()


@pytest.mark.parametrize("with_sidebar,unknown_study", [(False, False), (True, False), (True, True)])
def test_unmatched_failures_survive_workspace_until_first_good_sibling(
        qt_app, tmp_path, with_sidebar, unknown_study):
    from pydicom import dcmread
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider

    files = [_source(tmp_path, z, "CT") for z in range(5)]
    broken = files[1::2]
    good = [p.read_bytes() for p in broken]
    tag = b"\x20\x00\x0d\x00UI" if unknown_study else b"\x28\x00\x10\x00US"
    for path, data in zip(broken, good):
        path.write_bytes(data.replace(tag, tag[:4] + b"XX"))
    selected = broken.copy()
    if with_sidebar:
        other = _source(tmp_path, 7, "CT")
        ds = dcmread(other)
        ds.SeriesInstanceUID = "2.25.52"
        ds.save_as(other, enforce_file_format=True)
        selected.append(other)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        doc = tmp_path / "pending.voxworkspace"
        manager = app.workspaceDocumentController
        app.panelController._handle_scan_process(_scan(selected, tmp_path), final=True)
        before = app._series_catalog.snapshot()
        assert len(before.pending_sources) == len(before.pending_evidence) == 2
        assert manager.dirty
        assert manager.save_to(doc)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        payload = doc.read_bytes()
        assert all(path.name.encode() not in payload for path in broken)
        assert manager.newWorkspace()
        assert not app._series_catalog.snapshot().pending_sources
        assert manager.restore_from(doc)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        restored = app._series_catalog.snapshot()
        assert restored.pending_sources == before.pending_sources
        assert restored.pending_evidence == before.pending_evidence
        assert read_document(doc)["version"] == 3
        app.panelController._handle_scan_process(merge_import_snapshot(_scan(files[::2], tmp_path), restored),
                                                 final=True)
        restored = app._series_catalog.snapshot()
        assert not restored.pending_sources and not restored.pending_evidence
        current = restored["2.25.30"]
        assert len(current.unreadable_instances) == 2
        with pytest.raises(VolumeBuildError):
            VolumeManager.plan_reconstruction(current)
        for path, data in zip(broken, good):
            path.write_bytes(data)
        app.panelController._handle_scan_process(merge_import_snapshot(_scan(broken, tmp_path), restored),
                                                 final=True)
        restored = app._series_catalog.snapshot()
        assert not restored["2.25.30"].unreadable_instances
        VolumeManager.plan_reconstruction(restored["2.25.30"])
        assert manager.save_to(doc)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        repaired = read_document(doc)
        assert repaired["version"] == 2
        assert "pendingSources" not in repaired and "pendingEvidence" not in repaired
    finally:
        app.shutdown()


@pytest.mark.parametrize("kind,packed", [("CT", False), ("CT", True), ("DX", False)])
def test_reopen_restore_then_complete_known_gaps(tmp_path, kind, packed):
    originals = [_source(tmp_path, z, kind) for z in range(5)]
    missing_paths = originals[1::2]
    saved = [path.read_bytes() for path in missing_paths]
    doc = tmp_path / "gaps.voxworkspace"
    store = LocalImportStore()
    try:
        for path, raw in zip(missing_paths, saved):
            damaged = raw.replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX")
            assert damaged != raw
            path.write_bytes(damaged)
        if packed:
            archive = tmp_path / "study.zip"
            with ZipFile(archive, "w") as out:
                for path in originals:
                    out.write(path, path.name)
            files = store.prepare([archive])
        else:
            files = originals
        snapshot = _scan(files, tmp_path)
        series, = snapshot.series
        assert snapshot.unreadable_file_count == len(series.unreadable_instances) == 2
        assert [i.instance_number for i in series.instances] == [1, 3, 5]
        manifest = source_manifest(series, store, doc)
        assert len(manifest["instances"]) == 3
        doc.write_bytes(dumps(validate_document(_document(manifest))))
    finally:
        store.cleanup()

    for path in missing_paths:
        path.unlink()
    fresh = LocalImportStore()
    try:
        document = read_document(doc)
        assert document["version"] == 3
        restored, missing = load_referenced_series(document, doc, fresh)
        assert not missing
        current, = restored.series
        assert current.unreadable_instances == series.unreadable_instances
        for path, raw, left in zip(missing_paths, saved, (1, 0)):
            with pytest.raises(VolumeBuildError):
                VolumeManager.plan_reconstruction(current)
            path.write_bytes(raw)
            current, = merge_import_snapshot(_scan([path], tmp_path),
                                               {current.series_instance_uid: current}).series
            assert len(current.unreadable_instances) == left
        assert [i.instance_number for i in current.instances] == [1, 2, 3, 4, 5]
        repaired = source_manifest(current, fresh, doc)
        assert "unreadableInstances" not in repaired
        assert validate_document(_document(repaired))["version"] == 2
        with pytest.raises(ValueError):
            validate_document(dict(_document(repaired), version=3))
        if kind == "CT":
            VolumeManager.plan_reconstruction(current)
        else:
            with pytest.raises(VolumeBuildError):
                VolumeManager.plan_reconstruction(current)
    finally:
        fresh.cleanup()


@pytest.mark.parametrize("invalid", [None, "abc", [["1"]], [["1", 2]], [["1", "x" * 129]]])
def test_workspace_rejects_invalid_gap_record(tmp_path, invalid):
    series, = _scan([_source(tmp_path, 0, "CT")], tmp_path).series
    store = LocalImportStore()
    try:
        manifest = source_manifest(series, store, tmp_path / "gaps.voxworkspace")
        manifest["unreadableInstances"] = invalid
        with pytest.raises(ValueError):
            validate_document(_document(manifest))
    finally:
        store.cleanup()


@pytest.mark.parametrize("unknown_study", [False, True])
def test_new_gap_in_a_saved_secondary_phase_blocks_relink(tmp_path, unknown_study):
    from pydicom import dcmread
    sources = []
    for phase in range(1, 4):
        folder = tmp_path / f"phase-{phase}"
        folder.mkdir()
        for z in (0, 2, 4):
            path = _source(folder, z, "CT")
            ds = dcmread(path)
            ds.SeriesInstanceUID = f"2.25.{15 + phase}"
            ds.SeriesDescription = f"Dynamic phase {phase}"
            ds.SpacingBetweenSlices = ds.SliceThickness = 2
            ds.save_as(path, enforce_file_format=True)
            sources.append(path)
    series = _scan(sources, tmp_path).series
    assert len(series) == 3 and all(len(s.phases) == 3 for s in series)
    store = LocalImportStore()
    try:
        doc = tmp_path / "phases.voxworkspace"
        first = next(s for s in series if s.series_instance_uid == "2.25.16")
        document = validate_document(_document(source_manifest(first, store, doc)))
        clean, missing = load_referenced_series(document, doc, store)
        assert not missing and len(clean.series[0].phases) == 3
        extra = _source(tmp_path, 1, "CT")
        ds = dcmread(extra)
        ds.SeriesInstanceUID = "2.25.17"
        ds.save_as(extra, enforce_file_format=True)
        tag = b"\x20\x00\x0d\x00UI" if unknown_study else b"\x28\x00\x10\x00US"
        extra.write_bytes(extra.read_bytes().replace(tag, tag[:4] + b"XX"))
        with pytest.raises(ValueError) as raised:
            load_referenced_series(document, doc, store, extra_paths=[extra])
        assert raised.value.args[0].key == "import.incompleteSeries"
    finally:
        store.cleanup()


@pytest.mark.parametrize("unknown_study", [False, True])
def test_only_damaged_new_files_update_reconstruction_at_final_snapshot(tmp_path, unknown_study):
    from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker
    paths = [_source(tmp_path, z, "CT") for z in range(5)]
    current, = _scan(paths[::2], tmp_path).series
    bad = paths[1::2]
    for path in bad:
        tag = b"\x20\x00\x0d\x00UI" if unknown_study else b"\x28\x00\x10\x00US"
        path.write_bytes(path.read_bytes().replace(tag, tag[:4] + b"XX"))
    worker = DicomScanWorker(bad, base_series={current.series_instance_uid: current})
    worker.process_report_interval = 0
    previews, finished, errors = [], [], []
    worker.process.connect(previews.append)
    worker.finished.connect(finished.append)
    worker.failed.connect(errors.append)
    try:
        worker.run()
        assert not errors and not previews and not worker.recent_paths
        result, = finished
        updated, = result.series
        assert result.unreadable_file_count == 2 and not result.incoming_series_uids
        assert updated.instances == current.instances and len(updated.unreadable_instances) == 2
    finally:
        worker.store.cleanup()


def test_saved_incomplete_stack_restores_visible_warning_slice_and_measurement(scene, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    window, app, warnings = scene
    panel, ws = app.panelController, app.workspaceController
    folder = tmp_path / "source"
    folder.mkdir()
    paths = [_source(folder, z, "CT") for z in range(5)]
    for path in paths[1::2]:
        path.write_bytes(path.read_bytes().replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX"))
    assert panel._start_import([folder])
    wait_until(lambda: not panel.scanning)
    dismiss_import_result(window, panel)
    click(window, find(window, "homeOpenSelected"))
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    ws.activeViewport.setSliceIndex(1)
    wait_until(lambda: committed(ws.activeViewport, 1))
    key = draw_length(ws.activeViewport)
    manager = app.workspaceDocumentController
    doc = tmp_path / "partial.voxworkspace"
    assert manager.save_to(doc)
    wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    assert read_document(doc)["version"] == 3
    # The layout can settle after saving. Discard only the live test session.
    monkeypatch.setattr(manager, "_ask_new_workspace", lambda: QMessageBox.Discard)
    assert manager.newWorkspace()
    assert not app._series_catalog.snapshot()
    assert manager.restore_from(doc)
    wait_until(lambda: not manager.busy, timeout=15000)
    assert not manager.isError, manager.message
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 1))
    restored = ws.activeViewport
    assert restored._frame_meta.instance_meta.instance_number == 3
    assert restored._measure_controller.visible_measurements[0].measurement_id == key
    assert panel.activeViewTypes == ["2d", "tag"]
    assert not find(window, "openView-mpr").isEnabled()
    notice = find(window, "viewportQuantificationNotice")
    assert notice.isVisible() and "补齐" in notice.property("text")
    assert window.grabWindow().save(str(tmp_path / "restored-warning.png"))
    assert not warnings, warnings


@pytest.mark.parametrize("repeat", [False, True])
@pytest.mark.parametrize("on_open", [False, True])
def test_restored_gap_distinguishes_same_file_from_reused_uid(tmp_path, repeat, on_open):
    from pydicom import dcmread

    files = [_source(tmp_path, z, "CT") for z in range(5)]
    for file in files[3:]:
        ds = dcmread(file)
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = "2.25.506"
        ds.save_as(file, enforce_file_format=True)
    original = files[3].read_bytes()
    for file in files[3:]:
        file.write_bytes(file.read_bytes().replace(b"\x28\x00\x10\x00US", b"\x28\x00\x10\x00XX"))
    store = LocalImportStore()
    try:
        doc = tmp_path / "incomplete.voxworkspace"
        series, = _scan(files[:4], tmp_path).series
        manifest = source_manifest(series, store, doc)
        doc.write_bytes(dumps(validate_document(_document(manifest))))
        extra = [files[3 if repeat else 4]]
        restored, missing = load_referenced_series(read_document(doc), doc, store,
                                                   extra_paths=extra if on_open else ())
        assert not missing
        current, = restored.series
        if not on_open:
            updated = merge_import_snapshot(_scan(extra, tmp_path), {current.series_instance_uid: current})
            if updated.series:
                current, = updated.series
        files[3].write_bytes(original)
        repaired, = merge_import_snapshot(_scan([files[3]], tmp_path), {current.series_instance_uid: current}).series
        if repeat:
            assert not repaired.unreadable_instances
            assert not repaired.unreadable_evidence
            VolumeManager.plan_reconstruction(repaired)
        else:
            assert repaired.unreadable_instances
            with pytest.raises(VolumeBuildError):
                VolumeManager.plan_reconstruction(repaired)
    finally:
        store.cleanup()


@pytest.mark.parametrize("payload", [
    None, [1], [["1", "2", "x" * 64]], [["2", "3", "a" * 64]], [[[], "2", "a" * 64]],
])
def test_invalid_or_unrelated_failure_evidence_is_rejected(tmp_path, payload):
    series, = _scan([_source(tmp_path, 0, "CT")], tmp_path).series
    store = LocalImportStore()
    try:
        manifest = source_manifest(series, store, tmp_path / "gaps.voxworkspace")
        manifest["unreadableInstances"] = [["1", "2"]]
        manifest["unreadableEvidence"] = payload
        with pytest.raises(ValueError):
            validate_document(_document(manifest))
    finally:
        store.cleanup()


@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("unknown", [False, True])
@pytest.mark.parametrize("start_over", [False, True])
def test_early_damaged_files_survive_until_the_first_readable_sibling(tmp_path, mixed, unknown, start_over):
    from pydicom import dcmread
    from voxplane.application.series_catalog import SeriesCatalog
    from voxplane.application.view_capabilities import view_capabilities
    from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker

    catalog = SeriesCatalog()

    def submit(paths):
        worker = DicomScanWorker(paths, base_series=catalog.snapshot())
        finished, errors = [], []
        worker.finished.connect(finished.append)
        worker.failed.connect(errors.append)
        worker.run()
        assert not errors and len(finished) == 1
        catalog.update(finished[0])
        return finished[0]

    files = [_source(tmp_path, z, "CT") for z in range(5)]
    damaged = files[1::2]
    originals = [p.read_bytes() for p in damaged]
    for file, data in zip(damaged, originals):
        tag = b"\x20\x00\x0d\x00UI" if unknown else b"\x28\x00\x10\x00US"
        file.write_bytes(data.replace(tag, tag[:4] + b"XX"))
    batch = list(damaged)
    if mixed:
        unrelated = _source(tmp_path, 10, "CT")
        ds = dcmread(unrelated)
        ds.SeriesInstanceUID = "2.25.701"
        ds.save_as(unrelated, enforce_file_format=True)
        batch.insert(0, unrelated)
    first = submit(batch)
    assert first.unreadable_file_count == 2
    assert catalog.get_series("2.25.30") is None
    if mixed:
        assert not catalog.get_series("2.25.701").unreadable_instances
    if start_over:
        catalog.replace(None)
    second = submit(files[::2])
    assert not second.unreadable_file_count and second.dicom_file_count == 3
    record = catalog.get_series("2.25.30")
    if start_over:
        assert not record.unreadable_instances
        return
    assert len(record.unreadable_instances) == 2
    assert not view_capabilities(record).permits("mpr")
    with pytest.raises(VolumeBuildError):
        VolumeManager.plan_reconstruction(record)
    for path, raw, left in zip(damaged, originals, (1, 0)):
        path.write_bytes(raw)
        submit([path])
        record = catalog.get_series("2.25.30")
        assert len(record.unreadable_instances) == left
    assert view_capabilities(record).permits("mpr")
    VolumeManager.plan_reconstruction(record)
